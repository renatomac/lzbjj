import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.db import close_old_connections
from django.test import TransactionTestCase, skipUnlessDBFeature, override_settings
from django.core.exceptions import ValidationError
from crm.models import Member
from .models import MembershipBilling, Invoice
from .member_services import issue_invoice
from .models import PaymentAttempt, PaymentOperation
from .services import begin_checkout
from .operations import request_operation
from api.authorize_net import AuthorizeNetClient


@override_settings(AUTHORIZE_ENVIRONMENT="sandbox", SANDBOX_AUTHORIZE_API_URL="", SANDBOX_AUTHORIZE_LOGIN_ID="test-merchant",
                   SANDBOX_AUTHORIZE_TRANSACTION_KEY="test-key", SANDBOX_AUTHORIZE_PUBLIC_ORIGIN="https://academy.example",
                   SANDBOX_AUTHORIZE_SIGNATURE_KEY="AB" * 64, SANDBOX_AUTHORIZE_CHECKOUT_ENABLED=True, SANDBOX_AUTHORIZE_REFUNDS_ENABLED=True)
class PaymentConcurrencyTests(TransactionTestCase):
    def create_fixture(self):
        user = get_user_model().objects.create_user(username="payer", email="payer@example.com", is_staff=True, is_superuser=True)
        member = Member.objects.create(first_name="Race", last_name="Test", date_of_birth=date(2000, 1, 1))
        invoice = Invoice.objects.create(payer=user, member=member, description="Race", amount="120.00",
            period_start=date(2030, 1, 1), period_end=date(2030, 1, 31), due_date=date(2030, 1, 1))
        return user, invoice

    def race(self, action):
        barrier = Barrier(2)
        def submit():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return action()
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(submit) for _ in range(2)]
            return [future.result(timeout=30) for future in futures]

    @skipUnlessDBFeature("has_select_for_update")
    def test_concurrent_checkout_dispatches_one_hosted_token(self):
        _, invoice = self.create_fixture()
        with patch.object(AuthorizeNetClient, "hosted_checkout", return_value="test-token") as hosted:
            self.race(lambda: begin_checkout(invoice))
        self.assertEqual(PaymentAttempt.objects.count(), 1)
        hosted.assert_called_once()

    @skipUnlessDBFeature("has_select_for_update")
    def test_concurrent_refunds_cannot_reserve_twice(self):
        user, invoice = self.create_fixture()
        attempt = PaymentAttempt.objects.create(invoice=invoice, environment="sandbox", merchant="test-merchant", state="settled", gateway_id="123")
        def refund():
            try:
                return request_operation(attempt, {"kind": "refund", "amount": 120, "reason": "Requested"}, user, uuid.uuid4()).state
            except ValidationError:
                return "blocked"
        with patch.object(AuthorizeNetClient, "transaction_details", return_value={"transactionStatus": "settledSuccessfully"}), \
             patch.object(AuthorizeNetClient, "refund_or_void", return_value="456") as dispatch:
            results = self.race(refund)
        self.assertEqual(sorted(results), ["blocked", "submitted"])
        self.assertEqual(PaymentOperation.objects.count(), 1)
        dispatch.assert_called_once()
    @skipUnlessDBFeature("has_select_for_update")
    def test_concurrent_invoice_confirmation_is_one_obligation(self):
        user = get_user_model().objects.create_user(username="race", email="race@example.com", is_staff=True)
        member = Member.objects.create(first_name="Race", last_name="Test", date_of_birth=date(2000, 1, 1))
        MembershipBilling.objects.create(member=member, payer=user, authority_confirmed_by=user, billing_start=date(2030, 1, 1))
        payload = dict(payer_id=user.pk, request_key=str(uuid.uuid4()), description="Race", period_start="2030-01-01",
                       period_end="2030-01-31", due_date="2030-01-01", amount="120.00")
        barrier = Barrier(2)
        def submit():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return issue_invoice(member, payload, user).pk
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(submit) for _ in range(2)]
            ids = [future.result(timeout=30) for future in futures]
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(Invoice.objects.count(), 1)
