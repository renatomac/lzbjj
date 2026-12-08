import uuid
from datetime import timedelta
from dateutil.relativedelta import relativedelta
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from crm.models import Member
from .forms import MembershipBillingForm, InvoiceRequestForm
from .models import Invoice, MembershipBilling, RecurringAgreement
from .member_services import require_billing_staff, configure_member, issue_invoice, cancel_invoice


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def member_billing(request, member_id):
    require_billing_staff(request.user)
    member = get_object_or_404(Member.objects.select_related("plan", "user"), pk=member_id)
    setup = MembershipBilling.objects.filter(member=member).first()
    initial = {"plan": member.plan_id, "payment_method": member.membership_payment_method,
               "payer": setup.payer_id if setup else member.user_id,
               "membership_start": member.membership_start_date, "membership_end": member.membership_end_date,
               "billing_start": setup.billing_start if setup else timezone.localdate()}
    form = MembershipBillingForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            configure_member(member, form.cleaned_data, request.user)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            return redirect("payments:member-billing", member_id=member.pk)
    return render(request, "payments/member_billing.html", {"member": member, "form": form, "setup": setup,
        "invoices": Invoice.objects.filter(member=member).select_related("attempt", "payer").order_by("-created_at"),
        "agreements": RecurringAgreement.objects.filter(member=member).order_by("-updated_at")})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def invoice_request(request, member_id):
    require_billing_staff(request.user)
    member = get_object_or_404(Member.objects.select_related("plan"), pk=member_id)
    setup = get_object_or_404(MembershipBilling.objects.select_related("payer"), member=member)
    start = max(setup.billing_start, timezone.localdate())
    initial = {"description": f"Membership — {member}", "period_start": start,
               "period_end": start + relativedelta(months=1) - timedelta(days=1), "due_date": start,
               "amount": member.plan.membership_price if member.plan else None}
    initial["include_enrollment"] = bool(member.plan and member.plan.enroll_price > 0 and not
        Invoice.objects.filter(member=member, cancelled_at__isnull=True, enrollment_amount__gt=0).exists())
    error = None
    if request.method == "POST" and "review_token" in request.POST:
        try:
            payload = signing.loads(request.POST["review_token"], salt="invoice-review", max_age=900)
            if payload["actor"] != request.user.pk or payload["member"] != member.pk:
                raise signing.BadSignature()
            invoice = issue_invoice(member, payload, request.user)
        except signing.BadSignature:
            error = "Review expired. Please review the payment request again."
        except ValidationError as exc:
            # Preserve the reviewed request and explain why no invoice was
            # created instead of silently resetting the user to a fresh form.
            return render(request, "payments/invoice_request_review.html", {
                "member": member, "payer": setup.payer, "invoice": payload,
                "error": "; ".join(exc.messages),
                "existing_invoices": Invoice.objects.filter(member=member, cancelled_at__isnull=True).order_by("-created_at"),
            }, status=409)
        else:
            return redirect("payments:share", invoice_id=invoice.pk)
    form = InvoiceRequestForm(request.POST if request.method == "POST" and "review_token" not in request.POST else None, initial=initial)
    form.fields["amount"].label = "Membership amount (enrollment is added separately)"
    form.fields["include_enrollment"].help_text = f"Plan enrollment fee: ${member.plan.enroll_price if member.plan else '0.00'}. Charged once; never added to monthly autopay."
    if request.method == "POST" and "review_token" not in request.POST and form.is_valid():
        payload = {k: str(form.cleaned_data[k]) for k in ("description", "period_start", "period_end", "due_date", "amount")}
        enrollment = member.plan.enroll_price if form.cleaned_data["include_enrollment"] and member.plan else 0
        payload["membership_amount"] = payload["amount"]
        payload["enrollment_amount"] = str(enrollment)
        payload["amount"] = str(form.cleaned_data["amount"] + enrollment)
        payload.update(actor=request.user.pk, member=member.pk, payer_id=setup.payer_id, request_key=str(uuid.uuid4()))
        return render(request, "payments/invoice_request_review.html", {"member": member, "payer": setup.payer,
            "invoice": payload, "review_token": signing.dumps(payload, salt="invoice-review")})
    return render(request, "payments/invoice_request.html", {"member": member, "form": form, "error": error})


@login_required
@require_POST
def invoice_cancel(request, invoice_id):
    require_billing_staff(request.user)
    invoice = get_object_or_404(Invoice, pk=invoice_id)
    try:
        cancel_invoice(invoice, request.user)
    except ValidationError as exc:
        return render(request, "payments/action_error.html", {"error": "; ".join(exc.messages)}, status=409)
    return redirect("payments:member-billing", member_id=invoice.member_id)
