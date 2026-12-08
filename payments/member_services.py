from django.core.exceptions import ValidationError, PermissionDenied
from django.db import transaction
from django.utils import timezone
from decimal import Decimal
import uuid
from django.contrib.auth import get_user_model
from crm.models import Member
from .models import Invoice, MembershipBilling, RecurringAgreement, PaymentAudit


def require_billing_staff(user):
    if not user.is_active or not (user.is_staff or user.is_superuser):
        raise PermissionDenied


def audit(user, member, action, reference):
    PaymentAudit.objects.create(actor=user, member=member, action=action, reference=str(reference))


def collection_active(member):
    return RecurringAgreement.objects.filter(member=member).exclude(state__in=["cancelled", "expired", "offered"]).exists()


@transaction.atomic
def configure_member(member, data, actor):
    require_billing_staff(actor)
    if not data.get("authority_confirmed"):
        raise ValidationError("Verify payer authority before configuring billing.")
    member = Member.objects.select_for_update().get(pk=member.pk)
    if collection_active(member):
        raise ValidationError("Cancel and reconcile the current autopay agreement before changing membership billing.")
    if not data.get("payer"):
        email = data.get("new_payer_email", "").strip().lower()
        from django.core.validators import validate_email
        validate_email(email)
        if get_user_model().objects.filter(email__iexact=email).exists():
            raise ValidationError("An account already uses this email. Select the existing payer.")
        data = dict(data)
        data["payer"] = get_user_model().objects.create_user(username="payer-" + uuid.uuid4().hex,
            email=email, password=None)
    setup = MembershipBilling.objects.filter(member=member).first()
    if setup and setup.payer_id != data["payer"].pk and Invoice.objects.filter(member=member, cancelled_at__isnull=True).exclude(attempt__state__in=["settled", "voided"]).exists():
        raise ValidationError("Existing invoices retain their authorized payer. Review and close them before changing the payer.")
    member.plan = data["plan"]
    member.membership_payment_method = data["payment_method"]
    member.membership_start_date = data["membership_start"]
    member.membership_end_date = data["membership_end"]
    member.save()
    setup, _ = MembershipBilling.objects.update_or_create(member=member, defaults={
        "payer": data["payer"], "billing_start": data["billing_start"], "authority_confirmed_by": actor})
    audit(actor, member, "membership_configured", setup.pk)
    return setup


@transaction.atomic
def issue_invoice(member, payload, actor):
    require_billing_staff(actor)
    member = Member.objects.select_for_update().get(pk=member.pk)
    setup = MembershipBilling.objects.select_related("payer").get(member=member)
    if collection_active(member):
        raise ValidationError("Autopay owns collection. Cancel and reconcile it before issuing a pay-now invoice.")
    if member.membership_payment_method != "credit_card":
        raise ValidationError("Use the member's manual payment form for this payment method.")
    if str(setup.payer_id) != str(payload["payer_id"]) or not setup.payer.is_active:
        raise ValidationError("Payer changed or is inactive. Review the invoice again.")
    existing = Invoice.objects.filter(request_key=payload["request_key"]).first()
    if existing:
        return existing
    if Invoice.objects.filter(member=member, cancelled_at__isnull=True,
                              period_start__lte=payload["period_end"], period_end__gte=payload["period_start"]).exists():
        raise ValidationError("An invoice already covers this billing period. Review it before creating another request.")
    enrollment = Decimal(str(payload.get("enrollment_amount", "0")))
    if enrollment < 0 or enrollment > Decimal(str(payload["amount"])):
        raise ValidationError("Invalid enrollment fee.")
    if enrollment:
        if not member.plan or enrollment != member.plan.enroll_price:
            raise ValidationError("The plan enrollment fee changed. Review the request again.")
        if Invoice.objects.filter(member=member, cancelled_at__isnull=True, enrollment_amount__gt=0).exists():
            raise ValidationError("An enrollment fee has already been invoiced for this member. Review that invoice first.")
    invoice = Invoice.objects.create(member=member, payer=setup.payer, **{k: payload[k] for k in (
        "description", "period_start", "period_end", "due_date", "amount", "request_key")}, enrollment_amount=enrollment)
    audit(actor, member, "invoice_issued", invoice.pk)
    return invoice


@transaction.atomic
def cancel_invoice(invoice, actor):
    require_billing_staff(actor)
    Member.objects.select_for_update().get(pk=invoice.member_id)
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    if hasattr(invoice, "attempt"):
        raise ValidationError("A hosted checkout exists. Reconcile it before any replacement; browser cancellation is not a void.")
    invoice.cancelled_at = timezone.now()
    invoice.save(update_fields=["cancelled_at"])
    audit(actor, invoice.member, "invoice_cancelled", invoice.pk)
