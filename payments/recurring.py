from datetime import timedelta
import logging
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import transaction
from django.utils import timezone
from crm.models import Member
from api.authorize_net import AuthorizeNetClient, GatewayRejected
from .config import settings
from .models import RecurringAgreement, MembershipBilling, Invoice, PaymentAttempt
from .member_services import require_billing_staff, collection_active, audit
from .checks import payment_configuration

CONSENT_VERSION = "monthly-v1"
logger = logging.getLogger(__name__)


def consent_text(agreement):
    return (f"I authorize the academy to store a payment reference at Authorize.net and charge ${agreement.amount} USD "
            f"monthly beginning {agreement.start_date.isoformat()} until I cancel. Short months use their last available day. "
            "I can request cancellation from this page. A charge already submitted may still complete; the academy must review it. "
            "Price or payer changes require cancellation of this agreement and a new consent.")


@transaction.atomic
def offer_autopay(member, source, start, actor):
    require_billing_staff(actor)
    member = Member.objects.select_for_update().get(pk=member.pk)
    setup = MembershipBilling.objects.get(member=member)
    if member.membership_payment_method != "credit_card" or not member.plan:
        raise ValidationError("Select a credit-card membership plan first.")
    if collection_active(member) or RecurringAgreement.objects.filter(member=member, state="offered").exists():
        raise ValidationError("An autopay agreement already exists. Review it before creating another.")
    if source.invoice.member_id != member.pk or source.invoice.payer_id != setup.payer_id or source.state != "settled":
        raise ValidationError("Choose a settled payment made by this payer for this student.")
    if start <= source.invoice.period_end or start <= timezone.localdate():
        raise ValidationError("Autopay must start in the future, after the paid invoice period.")
    if Invoice.objects.filter(member=member, cancelled_at__isnull=True, period_end__gte=start).exists():
        raise ValidationError("An existing invoice overlaps the autopay schedule.")
    agreement = RecurringAgreement.objects.create(member=member, payer=setup.payer, source_attempt=source,
        amount=member.plan.membership_price, start_date=start, environment=source.environment, merchant=source.merchant)
    audit(actor, member, "autopay_offered", agreement.pk)
    return agreement


def activate_autopay(identity, actor):
    if not settings.AUTHORIZE_AUTOPAY_ENABLED or payment_configuration(None):
        raise ValidationError("Autopay is not enabled or configured.")
    client = AuthorizeNetClient()
    with transaction.atomic():
        candidate = RecurringAgreement.objects.get(pk=identity)
        Member.objects.select_for_update().get(pk=candidate.member_id)
        agreement = RecurringAgreement.objects.select_for_update().select_related("source_attempt__invoice").get(pk=identity)
        if actor.pk != agreement.payer_id or not actor.is_active:
            raise PermissionDenied
        if agreement.state not in {"offered", "activation_failed"}:
            return agreement
        if (agreement.environment, agreement.merchant) != (client.environment, client.login_id):
            raise ValidationError("This agreement belongs to a different gateway environment.")
        if agreement.revoked_at or agreement.start_date <= timezone.localdate() or RecurringAgreement.objects.filter(
                member=agreement.member).exclude(pk=agreement.pk).exclude(state__in=["cancelled", "expired", "offered"]).exists():
            raise ValidationError("Review the start date and existing collection before continuing.")
        if Invoice.objects.filter(member=agreement.member, cancelled_at__isnull=True, period_end__gte=agreement.start_date).exists():
            raise ValidationError("An invoice overlaps this schedule. Ask staff to review it.")
        if not MembershipBilling.objects.filter(member=agreement.member, payer=actor).exists():
            raise ValidationError("Billing authorization has changed.")
        agreement.consent_at = timezone.now()
        agreement.consent_version = CONSENT_VERSION
        agreement.consent_text = consent_text(agreement)
        agreement.state = "preparing"
        agreement.save()
        audit(actor, agreement.member, "autopay_consent", agreement.pk)
    dispatched = False
    try:
        # Recheck the trusted source payment; browser profile IDs are never used.
        tx = client.transaction_details(agreement.source_attempt.gateway_id)
        from .services import apply_transaction
        source = apply_transaction(tx, client.environment, client.login_id)
        if not source or source.state != "settled":
            raise ValueError("Source payment requires review")
        if agreement.customer_profile_id and agreement.payment_profile_id:
            customer, payment = agreement.customer_profile_id, agreement.payment_profile_id
        else:
            customer, payment = client.profile_from_transaction(agreement.source_attempt)
        agreement.customer_profile_id, agreement.payment_profile_id = customer, payment
        agreement.save(update_fields=["customer_profile_id", "payment_profile_id"])
        # A cancellation concurrent with profile creation must stop subscription dispatch.
        with transaction.atomic():
            current = RecurringAgreement.objects.select_for_update().get(pk=identity)
            if current.revoked_at:
                current.state = "cancelled"
                current.save()
                return current
            current.state = "dispatching"
            current.save()
        dispatched = True
        subscription_id = client.create_subscription(agreement)
        with transaction.atomic():
            current = RecurringAgreement.objects.select_for_update().get(pk=identity)
            current.subscription_id = subscription_id
            current.state = "cancel_requested" if current.revoked_at else "active"
            current.save()
        if current.revoked_at:
            cancel_autopay(current.pk, actor)
        return current
    except Exception as exc:
        # Never treat a timeout, duplicate response, or unexpected server error as
        # proof that subscription creation failed. Schema and missing-profile
        # rejections explicitly reject creation; a later payer retry can reuse
        # the saved profile once the gateway makes it available.
        rejected = isinstance(exc, GatewayRejected) and exc.codes in {("E00003",), ("E00040",)}
        retryable = not dispatched or rejected
        with transaction.atomic():
            current = RecurringAgreement.objects.select_for_update().get(pk=identity)
            if current.state != "cancelled":
                current.state = ("cancelled" if current.revoked_at else "activation_failed") if retryable else (
                    "cancel_requested" if current.revoked_at else "unknown")
                current.save(update_fields=["state", "updated_at"])
                audit(actor, current.member, "autopay_activation_failed" if retryable else "autopay_activation_unknown", current.pk)
        # Gateway text can contain private data; emit validated codes only.
        logger.warning("Autopay activation failed: agreement=%s stage=%s type=%s codes=%s", identity,
                       "subscription" if dispatched else "preparation", type(exc).__name__,
                       ",".join(exc.codes) if isinstance(exc, GatewayRejected) else "")
        return RecurringAgreement.objects.get(pk=identity)


def recover_autopay(identity, gateway_id, actor):
    """Link verified existing gateway evidence; never create a subscription."""
    require_billing_staff(actor)
    if not isinstance(gateway_id, str) or not gateway_id.isdigit() or gateway_id == "0":
        raise ValidationError("Enter a valid Authorize.net subscription ID.")
    client = AuthorizeNetClient()
    candidate = RecurringAgreement.objects.get(pk=identity)
    if (candidate.environment, candidate.merchant) != (client.environment, client.login_id):
        raise ValidationError("Switch to this agreement's gateway environment before recovery.")
    try:
        remote = client.subscription(gateway_id)
    except Exception:
        raise ValidationError("Could not verify the subscription with Authorize.net. Nothing was resubmitted.") from None
    from .services import money
    with transaction.atomic():
        Member.objects.select_for_update().get(pk=candidate.member_id)
        item = RecurringAgreement.objects.select_for_update().get(pk=identity)
        schedule = remote.get("paymentSchedule") or {}
        profile = remote.get("profile") or {}
        try:
            matches = (remote.get("name") == item.reference and money(remote.get("amount")) == item.amount
                and str(schedule.get("startDate", ""))[:10] == item.start_date.isoformat()
                and str((schedule.get("interval") or {}).get("length")) == "1"
                and (schedule.get("interval") or {}).get("unit") == "months"
                and str(schedule.get("totalOccurrences")) == "9999"
                and str(schedule.get("trialOccurrences", 0)) == "0"
                and bool(item.customer_profile_id) and bool(item.payment_profile_id)
                and str(profile.get("customerProfileId")) == item.customer_profile_id
                and str(profile.get("customerPaymentProfileId")) == item.payment_profile_id)
        except (ValueError, TypeError):
            matches = False
        if not matches or not item.consent_at or remote.get("status") not in {"active", "suspended", "canceled", "expired", "terminated"}:
            raise ValidationError("Gateway evidence does not match this agreement. No changes were made.")
        if item.state not in {"unknown", "cancel_requested"} or item.subscription_id:
            raise ValidationError("This agreement is not awaiting subscription recovery.")
        if RecurringAgreement.objects.filter(environment=item.environment, merchant=item.merchant,
                subscription_id=gateway_id).exclude(pk=item.pk).exists():
            raise ValidationError("This subscription is already linked to another agreement.")
        item.subscription_id = gateway_id
        status = remote["status"]
        item.state = "cancelled" if status == "canceled" else "expired" if status in {"expired", "terminated"} else status
        if item.revoked_at and item.state not in {"cancelled", "expired"}:
            item.state = "cancel_requested"
        item.save(update_fields=["subscription_id", "state", "updated_at"])
        audit(actor, item.member, "autopay_recovered", item.pk)
    if item.state == "cancel_requested":
        return cancel_autopay(item.pk, actor)
    return item


def cancel_autopay(identity, actor):
    with transaction.atomic():
        agreement = RecurringAgreement.objects.select_for_update().get(pk=identity)
        if not actor.is_active or not (actor.pk == agreement.payer_id or actor.is_staff or actor.is_superuser):
            raise PermissionDenied
        if agreement.state == "cancelled":
            return agreement
        agreement.revoked_at = agreement.revoked_at or timezone.now()
        agreement.state = "cancelled" if agreement.state in {"offered", "activation_failed"} else "cancel_requested"
        agreement.save()
        audit(actor, agreement.member, "autopay_cancel_requested", agreement.pk)
    if agreement.subscription_id:
        client = AuthorizeNetClient()
        if (client.environment, client.login_id) != (agreement.environment, agreement.merchant):
            raise ValidationError("Switch to this agreement's gateway scope to cancel it.")
        try:
            client.cancel_subscription(agreement.subscription_id)
            agreement.state = "cancelled"
            agreement.save(update_fields=["state", "updated_at"])
        except Exception:
            pass  # A scheduler reconciles status; do not claim cancellation completed.
    return agreement


def recurring_attempt(tx, environment, merchant):
    """Derive a unique obligation from authoritative ARB subscription occurrence."""
    from dateutil.relativedelta import relativedelta
    info = tx.get("subscription") or {}
    identity, occurrence = str(info.get("id", "")), info.get("payNum")
    if not identity:
        return None
    with transaction.atomic():
        agreement = RecurringAgreement.objects.select_for_update().filter(
            subscription_id=identity, environment=environment, merchant=merchant).first()
        if not agreement:
            return None
        if not str(occurrence).isdigit() or not 1 <= int(occurrence) <= 9999:
            raise ValueError("Invalid recurring payment occurrence")
        occurrence = int(occurrence)
        start = agreement.start_date + relativedelta(months=occurrence - 1)
        end = agreement.start_date + relativedelta(months=occurrence) - timedelta(days=1)
        invoice, _ = Invoice.objects.get_or_create(agreement=agreement, occurrence=occurrence, defaults={
            "member": agreement.member, "payer": agreement.payer, "description": "Monthly autopay",
            "period_start": start, "period_end": end, "due_date": start, "amount": agreement.amount})
        attempt, _ = PaymentAttempt.objects.get_or_create(invoice=invoice, defaults={"environment": environment, "merchant": merchant})
        return attempt


def refresh_agreement(agreement, client):
    if not agreement.subscription_id:
        return
    result = client.subscription(agreement.subscription_id)
    state = result.get("status")
    if state not in {"active", "suspended", "canceled", "expired", "terminated"}:
        raise ValueError("Unknown subscription state")
    with transaction.atomic():
        item = RecurringAgreement.objects.select_for_update().get(pk=agreement.pk)
        item.state = "cancelled" if state == "canceled" else "expired" if state in {"expired", "terminated"} else state
        if item.revoked_at and item.state not in {"cancelled", "expired"}:
            item.state = "cancel_requested"
        item.save()
    if item.state == "cancel_requested":
        cancel_autopay(item.pk, item.payer)
