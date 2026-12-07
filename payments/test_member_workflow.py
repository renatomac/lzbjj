from datetime import date
from django.core.exceptions import ValidationError
from django.urls import reverse
from crm.models import Plan
from django.test import TestCase, override_settings
from . import tests as fixtures
from .models import MembershipBilling, Invoice
from .member_services import configure_member, issue_invoice, cancel_invoice


@override_settings(AUTHORIZE_ENVIRONMENT="sandbox", SANDBOX_AUTHORIZE_API_URL="", SANDBOX_AUTHORIZE_LOGIN_ID="test-merchant",
                   SANDBOX_AUTHORIZE_TRANSACTION_KEY="test-key", SANDBOX_AUTHORIZE_PUBLIC_ORIGIN="https://academy.example",
                   SANDBOX_AUTHORIZE_SIGNATURE_KEY="AB" * 64, SANDBOX_AUTHORIZE_CHECKOUT_ENABLED=True)
class MemberWorkflowTests(TestCase):
    attempt = fixtures.CheckoutTests.attempt
    def setUp(self):
        fixtures.CheckoutTests.setUp(self)
        self.user.is_staff = True
        self.user.save()
        self.plan = Plan.objects.create(name="Monthly", description="", enroll_price=0, membership_price=120, duration_months=1)
        self.data = dict(plan=self.plan, payer=self.user, payment_method="credit_card", membership_start=date(2026, 11, 1),
                         membership_end=date(2027, 11, 1), billing_start=date(2026, 12, 1), authority_confirmed=True)
        configure_member(self.member, self.data, self.user)

    def test_member_setup_and_request_preview(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("payments:member-billing", args=[self.member.pk]))
        self.assertContains(response, "Create payment request")
        response = self.client.post(reverse("payments:invoice-request", args=[self.member.pk]), {
            "description": "December", "period_start": "2026-12-01", "period_end": "2026-12-31",
            "due_date": "2026-12-01", "amount": "120.00", "reviewed_existing_payments": "on"})
        self.assertContains(response, "Create $120.00 payment request")
        token = response.context["review_token"]
        for _ in range(2):
            confirmed = self.client.post(reverse("payments:invoice-request", args=[self.member.pk]), {"review_token": token})
            invoice = Invoice.objects.get(description="December")
            self.assertRedirects(confirmed, reverse("payments:share", args=[invoice.pk]))
        self.assertEqual(Invoice.objects.filter(description="December").count(), 1)

    def test_nonstaff_cannot_configure(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("payments:member-billing", args=[self.member.pk])).status_code, 403)

    def test_confirmation_conflict_stays_on_review_with_existing_invoice(self):
        self.client.force_login(self.user)
        url = reverse("payments:invoice-request", args=[self.member.pk])
        review = self.client.post(url, {"description": "Requested November", "period_start": "2026-11-01",
            "period_end": "2026-11-30", "due_date": "2026-11-01", "amount": "120.00",
            "reviewed_existing_payments": "on"})
        result = self.client.post(url, {"review_token": review.context["review_token"]})
        self.assertEqual(result.status_code, 409)
        self.assertTemplateUsed(result, "payments/invoice_request_review.html")
        self.assertContains(result, "An invoice already covers this billing period", status_code=409)
        self.assertContains(result, "Requested November", status_code=409)
        self.assertContains(result, reverse("payments:share", args=[self.invoice.pk]), status_code=409)
        self.assertEqual(Invoice.objects.filter(member=self.member).count(), 1)

    def test_cancel_unused_invoice_blocks_checkout(self):
        cancel_invoice(self.invoice, self.user)
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(self.url).status_code, 503)

    def test_attempt_prevents_invoice_cancellation(self):
        self.attempt()
        with self.assertRaises(ValidationError):
            cancel_invoice(self.invoice, self.user)
