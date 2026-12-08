from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from .config import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.urls import reverse

from api.authorize_net import AuthorizeNetClient
from .models import GatewayReceipt, Invoice, PaymentAttempt


def money(value):
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount <= 0 or amount > Decimal("99999999.99") or amount.as_tuple().exponent < -2:
            raise ValueError("Invalid amount")
        return amount.quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError):
        raise ValueError("Invalid amount") from None


def begin_checkout(invoice):
    from .member_services import collection_active
    if not settings.AUTHORIZE_CHECKOUT_ENABLED:
        raise ImproperlyConfigured("Checkout is disabled")
    from .checks import payment_configuration
    if payment_configuration(None):
        raise ImproperlyConfigured("Invalid checkout configuration")
    client = AuthorizeNetClient()
    origin = settings.AUTHORIZE_PUBLIC_ORIGIN.rstrip("/")
    parsed = urlsplit(origin)
    if not client.is_configured or parsed.scheme != "https" or not parsed.netloc or parsed.path or parsed.query or parsed.fragment or parsed.username:
        raise ImproperlyConfigured("Configure credentials and an HTTPS payment origin")
    with transaction.atomic():
        from crm.models import Member
        Member.objects.select_for_update().get(pk=invoice.member_id)
        invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
        if invoice.cancelled_at or collection_active(invoice.member):
            raise ImproperlyConfigured("Invoice is not eligible for pay-now collection")
        attempt, created = PaymentAttempt.objects.get_or_create(invoice=invoice, defaults={
            "environment": client.environment, "merchant": client.login_id,
        })
    if not created:
        return attempt, None, None
    # A lost response/crash never causes another token dispatch on retry.
    try:
        token = client.hosted_checkout(attempt, origin + reverse("payments:status", args=[attempt.pk]))
    except Exception:
        PaymentAttempt.objects.filter(pk=attempt.pk, state="preparing").update(state="unknown")
        attempt.refresh_from_db()
        return attempt, None, None
    PaymentAttempt.objects.filter(pk=attempt.pk, state="preparing").update(state="pending")
    return attempt, token, client.hosted_url


STATES = {
    "authorizedPendingCapture": "authorized", "capturedPendingSettlement": "captured",
    "settledSuccessfully": "settled", "declined": "declined", "voided": "voided",
    "underReview": "held", "FDSPendingReview": "held", "FDSAuthorizedPendingReview": "held",
}


def apply_transaction(tx, environment, merchant):
    """Shared reporting/webhook path. Returns None for unrelated historical payments."""
    from .operations import reconcile_operation
    operation_attempt = reconcile_operation(tx, environment, merchant)
    if operation_attempt:
        return operation_attempt
    reference = (tx.get("order") or {}).get("invoiceNumber") or tx.get("invoiceNumber")
    candidate = PaymentAttempt.objects.filter(reference=reference, environment=environment, merchant=merchant).first()
    if not candidate and tx.get("subscription"):
        from .recurring import recurring_attempt
        candidate = recurring_attempt(tx, environment, merchant)
    if not candidate:
        candidate = PaymentAttempt.objects.filter(gateway_id=str(tx.get("transId", "")), environment=environment, merchant=merchant).exclude(gateway_id="").first()
    if not candidate and tx.get("refTransId"):
        candidate = PaymentAttempt.objects.filter(gateway_id=str(tx["refTransId"]), environment=environment, merchant=merchant).exclude(gateway_id="").first()
    if not candidate:
        return None
    gateway_id = str(tx.get("transId", ""))
    if not gateway_id.isdigit() or gateway_id == "0" or len(gateway_id) > 32:
        raise ValueError("Invalid transaction identity")
    status = str(tx.get("transactionStatus", "unknown"))
    amount = money(tx.get("settleAmount") if status in {"settledSuccessfully", "refundSettledSuccessfully"} else tx.get("authAmount"))
    with transaction.atomic():
        attempt = PaymentAttempt.objects.select_for_update().select_related("invoice").get(pk=candidate.pk)
        recurring_match = bool(attempt.invoice.agreement_id and str((tx.get("subscription") or {}).get("id")) == attempt.invoice.agreement.subscription_id
                               and str((tx.get("subscription") or {}).get("payNum")) == str(attempt.invoice.occurrence))
        mismatch = ((reference != attempt.reference and not recurring_match) or amount != attempt.invoice.amount
                    or tx.get("transactionType") != "authCaptureTransaction"
                    or (tx.get("currencyCode") and tx["currencyCode"] != "USD")
                    or (attempt.gateway_id and attempt.gateway_id != gateway_id))
        if status in {"settledSuccessfully", "capturedPendingSettlement"} and str(tx.get("responseCode")) != "1":
            mismatch = True
        receipt, _ = GatewayReceipt.objects.get_or_create(environment=environment, merchant=merchant, gateway_id=gateway_id,
            defaults={"attempt": attempt, "amount": amount, "status": status})
        if receipt.attempt_id != attempt.pk:
            mismatch = True
        # An out-of-order lookup cannot erase an observed settlement.
        if receipt.status != "settledSuccessfully" or status in {"refundSettledSuccessfully", "voided"}:
            receipt.status = status[:40]
        receipt.review = bool(receipt.review or mismatch or status not in STATES)
        receipt.save()
        next_state = STATES.get(status, "review")
        if receipt.review or attempt.state == "review":
            attempt.state = "review"
        elif attempt.state != "settled" or next_state in {"voided", "review"}:
            attempt.state = next_state
        if not attempt.gateway_id:
            attempt.gateway_id = gateway_id
        attempt.save()
        # Only live, verified settlements enter the existing revenue ledger.
        if environment == "production" and attempt.state == "settled":
            from crm.models import Transaction, TransactionAllocation
            from django.utils import timezone
            record, created = Transaction.objects.get_or_create(transaction_id=gateway_id, defaults={
                "member": attempt.invoice.member, "amount": amount, "status": "settled",
                "invoice_number": attempt.reference, "matched_by": "invoice", "match_status": "matched",
                "processed_at": timezone.now(), "raw_response": {},
            })
            if not created and (record.member_id != attempt.invoice.member_id or record.amount != amount):
                attempt.state = "review"
                attempt.save()
            else:
                record.status = "settled"
                record.save(update_fields=["status"])
                TransactionAllocation.objects.get_or_create(transaction=record, member=attempt.invoice.member, defaults={"amount": amount})
        return attempt
