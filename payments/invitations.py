from urllib.parse import urlsplit
from django.conf import settings as django_settings
from django.core import signing
from django.core.mail import send_mail
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from .config import settings
from .models import Invoice
from .member_services import require_billing_staff, audit
from .views import secure

SALT = "payment-invitation-v1"


def invitation_url(invoice):
    origin = settings.AUTHORIZE_PUBLIC_ORIGIN.rstrip("/")
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username:
        raise ValidationError("Configure the public HTTPS payment origin before sharing links.")
    token = signing.dumps({"invoice": str(invoice.pk), "payer": invoice.payer_id,
        "email": invoice.payer.email}, salt=SALT)
    return origin + reverse("payments:invitation", args=[token])


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def share(request, invoice_id):
    require_billing_staff(request.user)
    invoice = get_object_or_404(Invoice.objects.select_related("payer", "member"), pk=invoice_id)
    error = notice = link = None
    try:
        if invoice.cancelled_at or not invoice.payer.is_active:
            raise ValidationError("This payment request is no longer available.")
        link = invitation_url(invoice)
        if request.method == "POST":
            if request.POST.get("action") != "email":
                raise ValidationError("Unknown sharing action.")
            if not invoice.payer.email:
                raise ValidationError("Add the authorized payer's email before sending.")
            try:
                sent = send_mail("Your membership payment request",
                    f"Please review your membership payment request for ${invoice.amount} USD.\n"
                    f"Enrollment: ${invoice.enrollment_amount}; membership: ${invoice.membership_amount}.\n\n"
                    f"{link}\n\nThis invitation expires in 3 days. Monthly autopay requires separate consent.",
                    django_settings.DEFAULT_FROM_EMAIL, [invoice.payer.email], fail_silently=False)
            except Exception:
                raise ValidationError("Email could not be sent. Check email configuration or use Copy payment link.") from None
            if sent != 1:
                raise ValidationError("The email backend did not accept the message. Use Copy payment link or try again.")
            audit(request.user, invoice.member, "payment_invitation_email", invoice.pk)
            notice = "Payment email accepted by the configured email backend."
    except ValidationError as exc:
        error = "; ".join(exc.messages)
    return secure(render(request, "payments/share.html", {"invoice": invoice, "link": link, "error": error, "notice": notice}))


@never_cache
@require_http_methods(["GET", "POST"])
def invitation(request, token):
    try:
        data = signing.loads(token, salt=SALT, max_age=3 * 24 * 60 * 60)
    except signing.BadSignature:
        return secure(render(request, "payments/action_error.html", {"error": "This invitation is invalid or expired. Ask the academy for a new link."}, status=400))
    invoice = get_object_or_404(Invoice.objects.select_related("payer"), pk=data["invoice"], payer_id=data["payer"],
        payer__email=data["email"], payer__is_active=True, cancelled_at__isnull=True)
    destination = reverse("payments:checkout", args=[invoice.pk])
    request.session.cycle_key()
    request.session["payment_invitation"] = token
    response = redirect(destination)
    response["Referrer-Policy"] = "no-referrer"
    return response
