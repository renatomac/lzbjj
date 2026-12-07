from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch
from urllib.parse import urlsplit
import uuid
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from crm.models import Plan
from . import tests as fixtures
from .models import Invoice, MembershipBilling
from .member_services import configure_member, issue_invoice
from .invitations import invitation_url
from .recurring import offer_autopay


@override_settings(AUTHORIZE_ENVIRONMENT="sandbox", SANDBOX_AUTHORIZE_PUBLIC_ORIGIN="https://academy.example",
                   SANDBOX_AUTHORIZE_LOGIN_ID="test-merchant", SANDBOX_AUTHORIZE_TRANSACTION_KEY="test-key",
                   SANDBOX_AUTHORIZE_API_URL="", SANDBOX_AUTHORIZE_SIGNATURE_KEY="AB" * 64,
                   SANDBOX_AUTHORIZE_CHECKOUT_ENABLED=True,
                   EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class InvitationTests(TestCase):
    def setUp(self):
        fixtures.CheckoutTests.setUp(self)
        self.staff = get_user_model().objects.create_user(username="staff", email="staff@example.invalid", is_staff=True)
        self.plan = Plan.objects.create(name="Monthly", description="", enroll_price=50, membership_price=120, duration_months=1)
        self.data = dict(plan=self.plan, payer=self.user, payment_method="credit_card", membership_start=date(2026, 11, 1),
            membership_end=date(2028, 1, 1), billing_start=date(2026, 12, 1), authority_confirmed=True)
        configure_member(self.member, self.data, self.staff)

    def payload(self, start=date(2026, 12, 1)):
        return dict(description="Enrollment and membership", period_start=start, period_end=start+timedelta(days=27),
                    due_date=start, amount="170.00", enrollment_amount="50.00", request_key=uuid.uuid4(), payer_id=self.user.pk)

    def test_enrollment_snapshot_and_monthly_only_autopay(self):
        invoice = issue_invoice(self.member, self.payload(), self.staff)
        self.assertEqual(invoice.membership_amount, Decimal("120.00"))
        with self.assertRaises(ValidationError):
            issue_invoice(self.member, self.payload(date(2027, 1, 1)), self.staff)
        from .models import PaymentAttempt
        source = PaymentAttempt.objects.create(invoice=invoice, state="settled", environment="sandbox", merchant="test")
        start = max(invoice.period_end + timedelta(days=1), timezone.localdate()+timedelta(days=1))
        agreement = offer_autopay(self.member, source, start, self.staff)
        self.assertEqual(agreement.amount, Decimal("120.00"))
        invoice.enrollment_amount = 40
        with self.assertRaises(ValidationError):
            invoice.save()

    def test_share_permissions_and_email_recipient(self):
        url = reverse("payments:share", args=[self.invoice.pk])
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url, {"action": "email"}).status_code, 403)
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(url), "Copy payment link")
        self.assertEqual(len(mail.outbox), 0)
        self.client.post(url, {"action": "email", "email": "attacker@example.invalid"})
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertIn("https://academy.example/payments/invite/", mail.outbox[0].body)

    def test_guest_invitation_grants_only_one_invoice_without_login(self):
        path = urlsplit(invitation_url(self.invoice)).path
        response = self.client.get(path)
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertContains(self.client.get(response.url), "Review payment")
        other = issue_invoice(self.member, self.payload(), self.staff)
        self.assertEqual(self.client.get(reverse("payments:checkout", args=[other.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("payments:invoices")).status_code, 302)
        from .models import PaymentAttempt
        attempt = PaymentAttempt.objects.create(invoice=self.invoice, environment="sandbox", merchant="test")
        self.assertEqual(self.client.get(reverse("payments:status", args=[attempt.pk])).status_code, 200)
        self.invoice.cancelled_at = timezone.now()
        self.invoice.save(update_fields=["cancelled_at"])
        self.assertEqual(self.client.get(reverse("payments:status", args=[attempt.pk])).status_code, 302)

    def test_expired_cancelled_and_wrong_payer_links(self):
        path = urlsplit(invitation_url(self.invoice)).path
        with patch("django.core.signing.time.time", return_value=__import__('time').time()+4*24*3600):
            self.assertEqual(self.client.get(path).status_code, 400)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(path).status_code, 302)
        self.invoice.cancelled_at = timezone.now()
        self.invoice.save(update_fields=["cancelled_at"])
        self.assertEqual(self.client.get(path).status_code, 404)

    def test_review_uses_plan_fee_not_browser_fee(self):
        self.client.force_login(self.staff)
        response = self.client.post(reverse("payments:invoice-request", args=[self.member.pk]), {
            "description": "First month", "period_start": "2026-12-01", "period_end": "2026-12-31",
            "due_date": "2026-12-01", "amount": "120.00", "include_enrollment": "on",
            "enrollment_amount": "1.00", "reviewed_existing_payments": "on"})
        self.assertContains(response, "$170.00")

    def test_guest_checkout_requires_csrf_and_dispatches_once(self):
        from django.test import Client
        from api.authorize_net import AuthorizeNetClient
        from .models import PaymentAttempt
        browser = Client(enforce_csrf_checks=True)
        browser.get(urlsplit(invitation_url(self.invoice)).path)
        checkout = reverse("payments:checkout", args=[self.invoice.pk])
        browser.get(checkout)
        self.assertEqual(browser.post(checkout).status_code, 403)
        token = browser.cookies["csrftoken"].value
        with patch.object(AuthorizeNetClient, "hosted_checkout", return_value="test-token") as hosted:
            self.assertEqual(browser.post(checkout, {"csrfmiddlewaretoken": token}).status_code, 200)
            self.assertEqual(browser.post(checkout, {"csrfmiddlewaretoken": token}).status_code, 302)
        hosted.assert_called_once()
        self.assertEqual(PaymentAttempt.objects.filter(invoice=self.invoice).count(), 1)
        with patch("django.core.signing.time.time", return_value=__import__('time').time()+4*24*3600):
            self.assertEqual(browser.get(checkout).status_code, 302)
