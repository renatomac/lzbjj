from django.core import signing
from .models import Invoice

SALT = "payment-invitation-v1"


def guest_invoices(request):
    """A payment invitation grants one invoice, never a CRM login."""
    try:
        data = signing.loads(request.session.get("payment_invitation", ""), salt=SALT, max_age=259200)
        return Invoice.objects.filter(pk=data["invoice"], payer_id=data["payer"],
            payer__email=data["email"], payer__is_active=True, cancelled_at__isnull=True)
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        return Invoice.objects.none()
