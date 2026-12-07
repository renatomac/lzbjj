from decimal import Decimal
import logging
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from api.authorize_net import AuthorizeNetClient
from .config import settings
from .checks import payment_configuration
from .models import PaymentAttempt, PaymentOperation
from .member_services import audit
from .services import money

logger = logging.getLogger(__name__)


def request_operation(attempt, data, actor, operation_id):
    if not actor.is_active or not actor.has_perm("payments.issue_refund"):
        raise PermissionDenied
    if not settings.AUTHORIZE_REFUNDS_ENABLED or payment_configuration(None):
        raise ValidationError("Refunds and voids are not enabled or configured.")
    client = AuthorizeNetClient()
    if (attempt.environment, attempt.merchant) != (client.environment, client.login_id):
        raise ValidationError("Payment belongs to another gateway environment.")
    amount = money(data["amount"])
    if data['kind'] not in {'refund', 'void'}:
        raise ValidationError('Unknown payment operation.')
    enrollment_refund = None
    if data['kind'] == 'refund':
        enrollment_refund = data.get('enrollment_refund_amount')
        membership_refund = data.get('membership_refund_amount')
        if enrollment_refund is None and membership_refund is None and not attempt.invoice.enrollment_amount:
            enrollment_refund, membership_refund = Decimal('0'), amount
        try:
            enrollment_refund, membership_refund = Decimal(str(enrollment_refund)), Decimal(str(membership_refund))
            if (not enrollment_refund.is_finite() or not membership_refund.is_finite()
                    or enrollment_refund < 0 or membership_refund < 0
                    or enrollment_refund.quantize(Decimal('.01')) != enrollment_refund
                    or membership_refund.quantize(Decimal('.01')) != membership_refund
                    or enrollment_refund + membership_refund != amount):
                raise ValueError()
        except (ValueError, ArithmeticError):
            raise ValidationError('Specify valid enrollment and membership portions that add up to the refund amount.')
    with transaction.atomic():
        attempt = PaymentAttempt.objects.select_for_update().get(pk=attempt.pk)
        existing = PaymentOperation.objects.filter(pk=operation_id).first()
        if existing:
            if (existing.attempt_id, existing.kind, existing.amount, existing.reason, existing.enrollment_refund_amount) != (attempt.pk, data["kind"], amount, data["reason"], enrollment_refund):
                raise ValidationError("This confirmation was already used for a different operation.")
            return existing
        if attempt.state not in {"settled", "captured", "authorized"}:
            raise ValidationError("Reconcile the payment before issuing a refund or void.")
        if attempt.operations.filter(state__in=["preparing", "unknown", "submitted"]).exists():
            raise ValidationError("A previous refund or void is still pending. Reconcile it before another operation.")
        reserved = attempt.operations.exclude(state="failed").aggregate(total=Sum("amount"))["total"] or Decimal("0")
        if amount + reserved > attempt.invoice.amount:
            raise ValidationError("Amount exceeds the remaining refundable balance, including pending requests.")
        if data['kind'] == 'refund':
            prior = attempt.operations.filter(kind='refund').exclude(state='failed')
            if prior.filter(enrollment_refund_amount__isnull=True).exists():
                raise ValidationError('Review the fee allocation of earlier refunds before submitting another refund.')
            used = prior.aggregate(enrollment=Sum('enrollment_refund_amount'), total=Sum('amount'))
            used_enrollment = used['enrollment'] or Decimal('0')
            used_membership = (used['total'] or Decimal('0')) - used_enrollment
            if (enrollment_refund + used_enrollment > attempt.invoice.enrollment_amount
                    or membership_refund + used_membership > attempt.invoice.membership_amount):
                raise ValidationError('Refund allocation exceeds the remaining enrollment or membership balance.')
        if data["kind"] == "void" and (amount != attempt.invoice.amount or reserved):
            raise ValidationError("A void must cancel the entire original payment and cannot overlap another operation.")
        operation = PaymentOperation.objects.create(pk=operation_id, attempt=attempt, actor=actor,
            kind=data["kind"], amount=amount, reason=data["reason"], enrollment_refund_amount=enrollment_refund)
        audit(actor, attempt.invoice.member, "payment_operation_reserved", operation.pk)
    try:
        original = client.transaction_details(attempt.gateway_id)
        eligible = original.get("transactionStatus") in ({"settledSuccessfully"} if operation.kind == "refund"
            else {"capturedPendingSettlement", "authorizedPendingCapture"})
        if not eligible:
            operation.state = "failed"
            operation.save(update_fields=["state"])
            raise ValidationError("The gateway payment state is not eligible for this operation.")
        identity = client.refund_or_void(operation, original)
        operation.gateway_id, operation.state = identity, "submitted"
        operation.save(update_fields=["gateway_id", "state"])
    except ValidationError:
        raise
    except Exception as exc:
        operation.state = "unknown"
        operation.save(update_fields=["state"])
        from api.authorize_net import GatewayRejected
        logger.warning("Payment operation failed: operation=%s type=%s codes=%s", operation.pk,
                       type(exc).__name__, ",".join(exc.codes) if isinstance(exc, GatewayRejected) else "")
    return operation


def reconcile_operation(tx, environment, merchant):
    identity = str(tx.get("transId", ""))
    reference = str(tx.get("refTransId", ""))
    with transaction.atomic():
        operation = PaymentOperation.objects.select_for_update().filter(gateway_id=identity,
            attempt__environment=environment, attempt__merchant=merchant).exclude(gateway_id="").first()
        if not operation:
            return None
        valid = operation.kind == "void" and identity == operation.attempt.gateway_id
        if operation.kind == "refund":
            valid = reference == operation.attempt.gateway_id and money(tx.get("settleAmount") or tx.get("authAmount")) == operation.amount
        if not valid:
            return None
        status = tx.get("transactionStatus")
        if operation.kind == "void" and status == "settledSuccessfully" and operation.state != "completed":
            operation.state = "review"
            operation.save(update_fields=["state"])
            PaymentAttempt.objects.filter(pk=operation.attempt_id).update(state="review")
            return PaymentAttempt.objects.get(pk=operation.attempt_id)
        completed = status == ("voided" if operation.kind == "void" else "refundSettledSuccessfully")
        if completed:
            operation.state = "completed"
            operation.completed_at = operation.completed_at or timezone.now()
            operation.save(update_fields=["state", "completed_at"])
            if operation.kind == "void":
                PaymentAttempt.objects.filter(pk=operation.attempt_id).update(state="voided")
                if environment == "production":
                    from crm.models import Transaction
                    Transaction.objects.filter(transaction_id=identity).update(status="voided")
        return operation.attempt
