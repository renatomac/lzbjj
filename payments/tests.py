import hashlib
import hmac
import json
import uuid
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import httpx
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.test import TestCase, Client, override_settings
from django.urls import reverse

from api.authorize_net import AuthorizeNetClient
from crm.models import Member, Transaction
from .models import Invoice, PaymentAttempt, GatewayReceipt, WebhookEvent
from .services import apply_transaction, begin_checkout, money


@override_settings(SANDBOX_AUTHORIZE_LOGIN_ID="test-merchant", SANDBOX_AUTHORIZE_TRANSACTION_KEY="test-key",
                   AUTHORIZE_ENVIRONMENT="sandbox", SANDBOX_AUTHORIZE_API_URL="", SANDBOX_AUTHORIZE_CHECKOUT_ENABLED=True,
                   SANDBOX_AUTHORIZE_PUBLIC_ORIGIN="https://academy.example", SANDBOX_AUTHORIZE_SIGNATURE_KEY="AB" * 64)
class CheckoutTests(TestCase):
    def setUp(self):
        network = patch("api.authorize_net.httpx.post", side_effect=AssertionError("Unexpected gateway network"))
        network.start()
        self.addCleanup(network.stop)
        self.user = get_user_model().objects.create_user(username="payer", email="payer@example.com", password="test-password")
        self.other = get_user_model().objects.create_user(username="other", email="other@example.com")
        self.member = Member.objects.create(first_name="Test", last_name="Student", user=self.user, date_of_birth=date(2000, 1, 1))
        self.invoice = Invoice.objects.create(payer=self.user, member=self.member, description="November tuition",
            period_start=date(2026, 11, 1), period_end=date(2026, 11, 30), due_date=date(2026, 11, 1), amount=Decimal("120.00"))
        self.url = reverse("payments:checkout", args=[self.invoice.pk])

    def attempt(self):
        return PaymentAttempt.objects.create(invoice=self.invoice, environment="sandbox", merchant="test-merchant")

    def tx(self, attempt, **changes):
        result = {"transId": "123", "order": {"invoiceNumber": attempt.reference}, "authAmount": "120.00",
                  "settleAmount": "120.00", "transactionStatus": "settledSuccessfully", "transactionType": "authCaptureTransaction", "responseCode": "1"}
        result.update(changes)
        return result

    def apply(self, tx):
        return apply_transaction(tx, "sandbox", "test-merchant")

    def test_authentication_and_object_access(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        for name in ("authorize-verify-transaction", "authorize-capture-payment"):
            self.assertIn(self.client.post(reverse("api:" + name)).status_code, [401, 403])
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.get(reverse("api:authorize-member-status", args=[self.member.pk])).status_code, 404)

    def test_csrf_and_tampering(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.post(self.url).status_code, 403)
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(self.url, {"amount": "1.00"}).status_code, 400)
        self.assertFalse(PaymentAttempt.objects.exists())

    @patch.object(AuthorizeNetClient, "hosted_checkout", return_value="test-hosted-token")
    def test_https_checkout_preserves_same_origin_csrf(self, hosted):
        from django.conf import settings
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(self.user)
        page = protected.get(self.url, secure=True)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page['Referrer-Policy'], 'same-origin')
        csrf = protected.cookies[settings.CSRF_COOKIE_NAME].value
        for origin in ('https://untrusted.example', 'null'):
            response = protected.post(self.url, {'csrfmiddlewaretoken': csrf}, secure=True,
                                      HTTP_ORIGIN=origin)
            self.assertEqual(response.status_code, 403)
        hosted.assert_not_called()
        # Browsers without Origin use the same-origin Referer fallback.
        response = protected.post(self.url, {'csrfmiddlewaretoken': csrf}, secure=True,
                                  HTTP_REFERER='https://testserver' + self.url)
        self.assertContains(response, 'Continue to Authorize.net')
        hosted.assert_called_once()

    @patch.object(AuthorizeNetClient, "hosted_checkout", return_value="secret-hosted-token")
    def test_checkout_handoff_and_replay(self, hosted):
        self.client.force_login(self.user)
        response = self.client.post(self.url)
        self.assertContains(response, "secret-hosted-token")
        self.assertContains(response, "https://test.authorize.net/payment/payment")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(self.client.post(self.url).status_code, 302)
        hosted.assert_called_once()
        self.assertNotIn("secret-hosted-token", str(list(PaymentAttempt.objects.values())))

    @patch.object(AuthorizeNetClient, "hosted_checkout", side_effect=TimeoutError)
    def test_unknown_never_retries(self, hosted):
        attempt, token, _ = begin_checkout(self.invoice)
        self.assertEqual(attempt.state, "unknown")
        self.assertIsNone(token)
        begin_checkout(self.invoice)
        hosted.assert_called_once()

    def test_return_cannot_mark_paid(self):
        attempt = self.attempt()
        self.client.force_login(self.user)
        response = self.client.get(reverse("payments:status", args=[attempt.pk]), {"success": "true", "transId": "123"})
        self.assertContains(response, "checking your payment")
        attempt.refresh_from_db()
        self.assertEqual(attempt.state, "preparing")

    def test_settlement_replay_and_stale_capture(self):
        attempt = self.attempt()
        for tx in [self.tx(attempt), self.tx(attempt), self.tx(attempt, transactionStatus="capturedPendingSettlement")]:
            self.assertEqual(self.apply(tx).state, "settled")
        self.assertEqual(GatewayReceipt.objects.count(), 1)
        self.assertEqual(Transaction.objects.count(), 0)

    def test_capture_is_not_paid(self):
        attempt = self.attempt()
        self.assertEqual(self.apply(self.tx(attempt, transactionStatus="capturedPendingSettlement")).state, "captured")

    def test_decline_hold_and_authorization_are_distinct(self):
        attempt = self.attempt()
        for remote, local in [("declined", "declined"), ("FDSPendingReview", "held"), ("authorizedPendingCapture", "authorized")]:
            self.assertEqual(self.apply(self.tx(attempt, transactionStatus=remote)).state, local)

    def test_bad_response_code_is_not_paid(self):
        attempt = self.attempt()
        self.assertEqual(self.apply(self.tx(attempt, responseCode="2")).state, "review")

    def test_receipt_access_is_scoped(self):
        attempt = self.attempt()
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("payments:status", args=[attempt.pk])).status_code, 404)

    def test_database_enforces_one_attempt(self):
        from django.db import IntegrityError, transaction
        self.attempt()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.attempt()

    def test_live_settlement_posts_once(self):
        attempt = self.attempt()
        attempt.environment = "production"
        attempt.save()
        for _ in range(2):
            apply_transaction(self.tx(attempt), "production", "test-merchant")
        self.assertEqual(Transaction.objects.count(), 1)
        self.assertEqual(Transaction.objects.get().allocations.count(), 1)

    def test_worker_retries_inbox_without_charge(self):
        from django.core.management import call_command
        from io import StringIO
        attempt = self.attempt()
        event = WebhookEvent.objects.create(environment="sandbox", merchant="test-merchant", notification_id=uuid.uuid4(),
                                           event_type="net.authorize.payment.authcapture.created", gateway_id="123")
        with patch.object(AuthorizeNetClient, "get_transactions_for_date_range", return_value=[]), \
             patch.object(AuthorizeNetClient, "unsettled_transactions", return_value=[]), \
             patch.object(AuthorizeNetClient, "transaction_details", return_value=self.tx(attempt)):
            call_command("reconcile_payments", stdout=StringIO())
        event.refresh_from_db()
        attempt.refresh_from_db()
        self.assertTrue(event.processed)
        self.assertEqual(attempt.state, "settled")

    def test_duplicate_requires_review(self):
        attempt = self.attempt()
        self.apply(self.tx(attempt))
        self.assertEqual(self.apply(self.tx(attempt, transId="456")).state, "review")
        self.assertEqual(GatewayReceipt.objects.count(), 2)

    def test_amount_mismatch_does_not_credit(self):
        attempt = self.attempt()
        self.assertEqual(self.apply(self.tx(attempt, settleAmount="1.00")).state, "review")

    def test_scope_mismatch_is_ignored(self):
        attempt = self.attempt()
        self.assertIsNone(apply_transaction(self.tx(attempt), "production", "test-merchant"))

    def test_invoice_snapshot_is_immutable(self):
        self.invoice.amount = Decimal("1.00")
        with self.assertRaises(ValidationError):
            self.invoice.save()

    def test_invalid_money(self):
        for value in ["NaN", "Infinity", "-1", "0", "1.001", "garbage", "100000000"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                money(value)

    def test_webhook_signature_replay_and_minimization(self):
        body = json.dumps({"notificationId": str(uuid.uuid4()), "eventType": "net.authorize.payment.authcapture.created",
                           "payload": {"id": "123", "sensitive": "DO-NOT-STORE"}}).encode()
        signature = "sha512=" + hmac.new(("AB" * 64).encode('ascii'), body, hashlib.sha512).hexdigest()
        url = reverse("payments:webhook")
        self.assertEqual(self.client.post(url, body, content_type="application/json").status_code, 403)
        binary_signature = "sha512=" + hmac.new(bytes.fromhex("AB" * 64), body, hashlib.sha512).hexdigest()
        self.assertEqual(self.client.post(url, body, content_type="application/json", HTTP_X_ANET_SIGNATURE=binary_signature).status_code, 403)
        for _ in range(2):
            self.assertEqual(self.client.post(url, body, content_type="application/json", HTTP_X_ANET_SIGNATURE=signature).status_code, 200)
        self.assertEqual(WebhookEvent.objects.count(), 1)
        self.assertNotIn("DO-NOT-STORE", str(list(WebhookEvent.objects.values())))
        self.assertEqual(self.client.post(url, body + b" ", content_type="application/json", HTTP_X_ANET_SIGNATURE=signature).status_code, 403)

    def test_bad_environment_and_host_fail_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            AuthorizeNetClient(environment="prodution")
        with override_settings(SANDBOX_AUTHORIZE_API_URL="https://other.example"), self.assertRaises(ImproperlyConfigured):
            AuthorizeNetClient()

    def test_hosted_request_never_retried(self):
        with patch("api.authorize_net.httpx.post", side_effect=httpx.ReadTimeout("timeout")) as post:
            with self.assertRaises(httpx.ReadTimeout):
                AuthorizeNetClient().hosted_checkout(self.attempt(), "https://academy.example/return")
            self.assertEqual(post.call_count, 1)

    @override_settings(SANDBOX_AUTHORIZE_CHECKOUT_ENABLED=False)
    def test_kill_switch(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(self.url).status_code, 503)
        self.assertFalse(PaymentAttempt.objects.exists())
