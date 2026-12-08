from django import forms
from django.contrib.auth import get_user_model
from crm.models import Member, Plan
from .models import Invoice


class MembershipBillingForm(forms.Form):
    plan = forms.ModelChoiceField(queryset=Plan.objects.all())
    payment_method = forms.ChoiceField(choices=Member.PaymentMethod.choices)
    payer = forms.ModelChoiceField(queryset=get_user_model().objects.filter(is_active=True), required=False, help_text="Choose an existing member or guardian account, or enter a new payer email below.")
    new_payer_email = forms.EmailField(required=False, label="New member or parent email")
    membership_start = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    membership_end = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    billing_start = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}), help_text="First reviewed billing date; no historical charges will be generated.")
    authority_confirmed = forms.BooleanField(label="I verified that this account is authorized to pay for this student.")

    def clean(self):
        data = super().clean()
        if bool(data.get("payer")) == bool(data.get("new_payer_email")):
            raise forms.ValidationError("Choose an existing payer OR enter a new payer email.")
        if data.get("new_payer_email") and get_user_model().objects.filter(email__iexact=data["new_payer_email"]).exists():
            raise forms.ValidationError("An account already uses this email. Select the existing payer account.")
        if data.get("membership_start") and data.get("membership_end") and data["membership_end"] <= data["membership_start"]:
            raise forms.ValidationError("Membership end must follow the start date.")
        return data


class InvoiceRequestForm(forms.ModelForm):
    include_enrollment = forms.BooleanField(required=False, label="Include the plan's one-time enrollment fee")
    reviewed_existing_payments = forms.BooleanField(label="I checked existing payments and confirmed this amount is outstanding.")

    class Meta:
        model = Invoice
        fields = ["description", "period_start", "period_end", "due_date", "amount"]
        widgets = {name: forms.DateInput(attrs={"type": "date"}) for name in ["period_start", "period_end", "due_date"]}


class AutopayOfferForm(forms.Form):
    source_attempt = forms.ModelChoiceField(queryset=None, label="Settled payment made by this payer")
    start_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    inventory_reviewed = forms.BooleanField(label="I checked the gateway and confirmed no existing subscription will collect this member's dues.")


class OperationForm(forms.Form):
    kind = forms.ChoiceField(choices=[("refund", "Refund settled payment"), ("void", "Void unsettled payment")])
    amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0.01)
    enrollment_refund_amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0, required=False,
        label="Enrollment refund", help_text="For a refund, specify both fee amounts; use zero when none is refunded. Leave blank for a void.")
    membership_refund_amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0, required=False,
        label="Membership refund")
    reason = forms.CharField(max_length=250)
    confirmed = forms.BooleanField(label="I confirm this refund or void and its amount.")

    def clean(self):
        data = super().clean()
        if data.get('kind') == 'refund':
            enrollment, membership = data.get('enrollment_refund_amount'), data.get('membership_refund_amount')
            if enrollment is None or membership is None:
                raise forms.ValidationError('Specify the enrollment and membership portions of this refund.')
            if data.get('amount') is not None and enrollment + membership != data['amount']:
                raise forms.ValidationError('Enrollment and membership refunds must add up to the refund amount.')
        return data
