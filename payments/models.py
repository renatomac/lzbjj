import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


def reference():
    return uuid.uuid4().hex[:20]


class Invoice(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    member = models.ForeignKey("crm.Member", on_delete=models.PROTECT)
    description = models.CharField(max_length=200)
    period_start = models.DateField()
    period_end = models.DateField()
    due_date = models.DateField()
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    enrollment_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default="USD", editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    request_key = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    agreement = models.ForeignKey("RecurringAgreement", on_delete=models.PROTECT, null=True, blank=True)
    occurrence = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["agreement", "occurrence"], name="unique_agreement_occurrence"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="invoice_positive_amount"),
            models.CheckConstraint(condition=models.Q(currency="USD"), name="invoice_usd"),
            models.CheckConstraint(condition=models.Q(period_end__gte=models.F("period_start")), name="invoice_period_order"),
        ]

    def clean(self):
        from .services import money
        try:
            money(self.amount)
        except ValueError:
            raise ValidationError({"amount": "Enter a positive amount with at most two decimal places."})
        if self.period_start and self.period_end and self.period_end < self.period_start:
            raise ValidationError("Period end must follow period start.")
        if self.enrollment_amount is not None and self.amount is not None and not 0 <= self.enrollment_amount <= self.amount:
            raise ValidationError("Enrollment must be between zero and the invoice total.")

    def save(self, *args, **kwargs):
        if not self._state.adding:
            original = type(self).objects.get(pk=self.pk)
            fields = ("payer_id", "member_id", "amount", "enrollment_amount", "currency", "description", "period_start", "period_end", "due_date")
            if any(getattr(original, f) != getattr(self, f) for f in fields):
                raise ValidationError("Issued invoices are immutable.")
        self.full_clean()
        return super().save(*args, **kwargs)

    @property
    def membership_amount(self):
        return self.amount - self.enrollment_amount


class PaymentAttempt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    invoice = models.OneToOneField(Invoice, on_delete=models.PROTECT, related_name="attempt")
    reference = models.CharField(max_length=20, unique=True, default=reference, editable=False)
    environment = models.CharField(max_length=16)
    merchant = models.CharField(max_length=64)
    state = models.CharField(max_length=24, default="preparing")
    gateway_id = models.CharField(max_length=32, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class GatewayReceipt(models.Model):
    """Allowlisted financial facts, including excess charges needing review."""
    attempt = models.ForeignKey(PaymentAttempt, on_delete=models.PROTECT, related_name="receipts")
    environment = models.CharField(max_length=16)
    merchant = models.CharField(max_length=64)
    gateway_id = models.CharField(max_length=32)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=40)
    review = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["environment", "merchant", "gateway_id"], name="unique_scoped_receipt")]


class WebhookEvent(models.Model):
    environment = models.CharField(max_length=16)
    merchant = models.CharField(max_length=64)
    notification_id = models.UUIDField()
    event_type = models.CharField(max_length=100)
    gateway_id = models.CharField(max_length=32, blank=True)
    processed = models.BooleanField(default=False)
    attempts = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["environment", "merchant", "notification_id"], name="unique_scoped_webhook")]


class MembershipBilling(models.Model):
    member = models.OneToOneField("crm.Member", on_delete=models.PROTECT, related_name="billing_setup")
    payer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    billing_start = models.DateField()
    authority_confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="verified_billing_setups")
    updated_at = models.DateTimeField(auto_now=True)


class RecurringAgreement(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    member = models.ForeignKey("crm.Member", on_delete=models.PROTECT)
    payer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    source_attempt = models.ForeignKey(PaymentAttempt, on_delete=models.PROTECT, related_name="recurring_agreements")
    reference = models.CharField(max_length=20, unique=True, default=reference)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    start_date = models.DateField()
    environment = models.CharField(max_length=16)
    merchant = models.CharField(max_length=64)
    state = models.CharField(max_length=24, default="offered")
    subscription_id = models.CharField(max_length=32, blank=True)
    customer_profile_id = models.CharField(max_length=32, blank=True)
    payment_profile_id = models.CharField(max_length=32, blank=True)
    consent_version = models.CharField(max_length=24, blank=True)
    consent_text = models.TextField(blank=True)
    consent_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="agreement_positive_amount")]


class PaymentOperation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    attempt = models.ForeignKey(PaymentAttempt, on_delete=models.PROTECT, related_name="operations")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=12, choices=[("refund", "Refund"), ("void", "Void")])
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    enrollment_refund_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    reason = models.CharField(max_length=250)
    state = models.CharField(max_length=24, default="preparing")
    gateway_id = models.CharField(max_length=32, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    @property
    def membership_refund_amount(self):
        if self.enrollment_refund_amount is None:
            return None
        return self.amount - self.enrollment_refund_amount

    class Meta:
        permissions = [("issue_refund", "Issue payment refunds and voids")]
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="operation_positive_amount"),
            models.CheckConstraint(condition=models.Q(enrollment_refund_amount__isnull=True) |
                (models.Q(enrollment_refund_amount__gte=0) & models.Q(enrollment_refund_amount__lte=models.F('amount'))),
                name='refund_enrollment_within_amount')]


class PaymentAudit(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True)
    member = models.ForeignKey("crm.Member", on_delete=models.PROTECT)
    action = models.CharField(max_length=60)
    reference = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
