from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from datetime import timedelta
from crm.models import Member
from .models import RecurringAgreement, PaymentAttempt, MembershipBilling
from .forms import AutopayOfferForm
from .member_services import require_billing_staff
from .recurring import offer_autopay, activate_autopay, cancel_autopay, consent_text, recover_autopay
from .config import settings


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def offer(request, member_id):
    require_billing_staff(request.user)
    member = get_object_or_404(Member, pk=member_id)
    setup = get_object_or_404(MembershipBilling, member=member)
    form = AutopayOfferForm(request.POST or None, initial={"start_date": timezone.localdate() + timedelta(days=1)})
    form.fields["source_attempt"].queryset = PaymentAttempt.objects.filter(invoice__member=member, invoice__payer=setup.payer, state="settled")
    if request.method == "POST" and form.is_valid():
        try:
            agreement = offer_autopay(member, form.cleaned_data["source_attempt"], form.cleaned_data["start_date"], request.user)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            return redirect("payments:autopay", agreement_id=agreement.pk)
    return render(request, "payments/autopay_offer.html", {"form": form, "member": member})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def agreement(request, agreement_id):
    agreements = RecurringAgreement.objects.select_related("member", "payer")
    if not (request.user.is_staff or request.user.is_superuser):
        agreements = agreements.filter(payer=request.user)
    item = get_object_or_404(agreements, pk=agreement_id)
    error = None
    if request.method == "POST":
        try:
            if request.POST.get("action") == "recover":
                recover_autopay(item.pk, request.POST.get("subscription_id", "").strip(), request.user)
            elif request.POST.get("action") == "cancel":
                cancel_autopay(item.pk, request.user)
            elif request.POST.get("action") == "activate" and request.POST.get("consent") == "on":
                activate_autopay(item.pk, request.user)
            else:
                raise ValidationError("Read and accept the recurring payment terms to continue.")
        except ValidationError as exc:
            error = "; ".join(exc.messages)
        else:
            return redirect("payments:autopay", agreement_id=item.pk)
    return render(request, "payments/autopay.html", {"agreement": item, "terms": consent_text(item), "error": error,
        "can_consent": item.payer_id == request.user.pk and settings.AUTHORIZE_AUTOPAY_ENABLED})
