import hashlib
import hmac
import json
import re
import uuid

from .config import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_GET, require_POST

from .models import Invoice, PaymentAttempt, WebhookEvent
from .services import begin_checkout
from .guest import guest_invoices


def payment_access(view):
    from functools import wraps
    from django.contrib.auth.views import redirect_to_login
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated and not guest_invoices(request).exists():
            return redirect_to_login(request.get_full_path(), login_url="login")
        return view(request, *args, **kwargs)
    return wrapped


def accessible_invoices(request):
    return visible_invoices(request.user) | guest_invoices(request)


def visible_invoices(user):
    invoices = Invoice.objects.select_related("member", "payer")
    if user.is_active and (user.is_staff or user.has_perm("payments.view_invoice")):
        return invoices
    return invoices.filter(payer=user) if user.is_active else invoices.none()


def secure(response):
    # Django's HTTPS CSRF checks need origin/referrer information for our own
    # forms. Still suppress referrers on the cross-origin hosted handoff.
    response["Referrer-Policy"] = "same-origin"
    response["Content-Security-Policy"] = "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; form-action 'self' https://test.authorize.net https://accept.authorize.net; frame-ancestors 'none'; base-uri 'none'"
    return response


@login_required(login_url="login")
@never_cache
@require_GET
def invoices(request):
    from .models import RecurringAgreement
    return secure(render(request, "payments/invoices.html", {"invoices": visible_invoices(request.user),
        "agreements": RecurringAgreement.objects.filter(payer=request.user)}))


@payment_access
@never_cache
@csrf_protect
def checkout(request, invoice_id):
    if request.method not in {"GET", "POST"}:
        return HttpResponse(status=405)
    invoice = get_object_or_404(accessible_invoices(request), pk=invoice_id)
    if request.method == "POST":
        if not guest_invoices(request).filter(pk=invoice.pk).exists() and (invoice.payer_id != request.user.pk or not request.user.is_active):
            return HttpResponse(status=403)
        if not settings.AUTHORIZE_CHECKOUT_ENABLED:
            return HttpResponse("Online payments are currently unavailable.", status=503)
        # No browser-supplied amount, card data, payer or gateway IDs are accepted.
        if set(request.POST) - {"csrfmiddlewaretoken"}:
            return HttpResponse("Unexpected checkout fields.", status=400)
        from django.core.exceptions import ImproperlyConfigured
        try:
            attempt, token, hosted_url = begin_checkout(invoice)
        except ImproperlyConfigured:
            return HttpResponse("Online payments are currently unavailable.", status=503)
        if token:
            return secure(render(request, "payments/handoff.html", {"token": token, "hosted_url": hosted_url, "invoice": invoice}))
        return redirect("payments:status", attempt_id=attempt.pk)
    return secure(render(request, "payments/review.html", {"invoice": invoice, "enabled": settings.AUTHORIZE_CHECKOUT_ENABLED}))


@payment_access
@never_cache
@require_GET
def status(request, attempt_id):
    attempt = get_object_or_404(PaymentAttempt.objects.select_related("invoice"), pk=attempt_id,
                               invoice__in=accessible_invoices(request))
    messages = {
        "settled": "Payment settled. Thank you.", "captured": "Payment received; awaiting settlement.",
        "authorized": "Payment authorized; not yet captured.", "held": "Payment is under review.",
        "declined": "Payment was declined. Contact the academy before trying again.",
        "voided": "Payment was voided. Contact the academy to review your balance.",
        "review": "Payment requires staff review. Please do not submit another payment.",
    }
    message = messages.get(attempt.state, "We are checking your payment. Please do not pay again. You can close this page and check billing history later.")
    if request.GET.get("format") == "json":
        return secure(JsonResponse({"state": attempt.state, "message": message}))
    return secure(render(request, "payments/status.html", {"attempt": attempt, "message": message}))


@csrf_exempt
@require_POST
def webhook(request):
    if len(request.body) > 65536:
        return HttpResponse(status=413)
    key = settings.AUTHORIZE_SIGNATURE_KEY
    signature = request.headers.get("X-ANET-Signature", "")
    if not re.fullmatch(r"[0-9a-fA-F]{128}", key) or not re.fullmatch(r"sha512=[0-9a-fA-F]{128}", signature, re.I):
        return HttpResponse(status=403)
    # Webhooks sign using the textual Signature Key, unlike transHashSHA2.
    # Confirmed against an actual sandbox gateway ping.
    expected = hmac.new(key.encode('ascii'), request.body, hashlib.sha512).hexdigest()
    if not hmac.compare_digest(expected, signature.split("=", 1)[1].lower()):
        return HttpResponse(status=403)
    try:
        body = json.loads(request.body)
        notification_id = uuid.UUID(body["notificationId"])
        event_type = body["eventType"]
        if not isinstance(event_type, str) or len(event_type) > 100:
            raise ValueError()
        gateway_id = str(body.get("payload", {}).get("id", "")) if event_type.startswith("net.authorize.payment.") else ""
        if gateway_id and (not gateway_id.isdigit() or len(gateway_id) > 32 or gateway_id == "0"):
            raise ValueError()
    except (ValueError, KeyError, TypeError, AttributeError):
        return HttpResponse(status=400)
    WebhookEvent.objects.get_or_create(environment=settings.AUTHORIZE_ENVIRONMENT,
        merchant=settings.AUTHORIZE_LOGIN_ID, notification_id=notification_id,
        defaults={"event_type": event_type, "gateway_id": gateway_id})
    return HttpResponse(status=200)
