import uuid
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch
from django.test import TestCase, override_settings
from django.core.exceptions import ValidationError, PermissionDenied
from django.utils import timezone
from crm.models import Plan
from . import tests as fixtures
from .models import MembershipBilling, RecurringAgreement, PaymentOperation, Invoice
from .recurring import offer_autopay, activate_autopay, cancel_autopay, recover_autopay
from .operations import request_operation
from .services import apply_transaction
from api.authorize_net import AuthorizeNetClient


@override_settings(AUTHORIZE_ENVIRONMENT="sandbox", SANDBOX_AUTHORIZE_API_URL="", SANDBOX_AUTHORIZE_LOGIN_ID="test-merchant",
                   SANDBOX_AUTHORIZE_TRANSACTION_KEY="test-key", SANDBOX_AUTHORIZE_PUBLIC_ORIGIN="https://academy.example",
                   SANDBOX_AUTHORIZE_SIGNATURE_KEY="AB" * 64, SANDBOX_AUTHORIZE_CHECKOUT_ENABLED=True, SANDBOX_AUTHORIZE_AUTOPAY_ENABLED=True,
                   SANDBOX_AUTHORIZE_REFUNDS_ENABLED=True)
class RecurringOperationTests(TestCase):
    tx = fixtures.CheckoutTests.tx
    def setUp(self):
        fixtures.CheckoutTests.setUp(self)
        self.user.is_staff = self.user.is_superuser = True
        self.user.save()
        plan = Plan.objects.create(name="Monthly", description="", enroll_price=0, membership_price=120, duration_months=1)
        self.member.plan = plan
        self.member.save()
        MembershipBilling.objects.create(member=self.member, payer=self.user, billing_start=date(2026, 12, 1), authority_confirmed_by=self.user)
        self.attempt = fixtures.CheckoutTests.attempt(self)
        self.attempt.state, self.attempt.gateway_id = "settled", "123"
        self.attempt.save()
        self.start = max(date(2026, 12, 1), timezone.localdate() + timedelta(days=1))

    def offer(self):
        return offer_autopay(self.member, self.attempt, self.start, self.user)

    def test_offer_does_not_charge_or_activate(self):
        agreement = self.offer()
        self.assertEqual(agreement.state, "offered")
        self.assertIsNone(agreement.consent_at)

    def test_price_change_after_cancellation_requires_new_consent(self):
        from .member_services import configure_member
        old = self.offer()
        old.state, old.subscription_id, old.consent_at = "active", "33", timezone.now()
        old.save()
        plan = Plan.objects.create(name="Changed monthly", description="", enroll_price=0,
                                   membership_price=125, duration_months=1)
        data = dict(plan=plan, payer=self.user, payment_method="credit_card",
                    membership_start=self.invoice.period_start, membership_end=self.start + timedelta(days=365),
                    billing_start=self.start, authority_confirmed=True)
        with self.assertRaises(ValidationError):
            configure_member(self.member, data, self.user)
        with patch.object(AuthorizeNetClient, "cancel_subscription"):
            cancel_autopay(old.pk, self.user)
        configure_member(self.member, data, self.user)
        replacement = self.offer()
        old.refresh_from_db()
        self.assertEqual(old.state, "cancelled")
        self.assertEqual(old.amount, Decimal("120.00"))
        self.assertEqual(replacement.amount, Decimal("125.00"))
        self.assertEqual(replacement.state, "offered")
        self.assertIsNone(replacement.consent_at)
        self.assertEqual(replacement.subscription_id, "")
        self.assertEqual(replacement.source_attempt_id, old.source_attempt_id)
        with self.assertRaises(ValidationError):
            self.offer()

    def test_one_day_initial_period_allows_next_day_monthly_start(self):
        from .models import PaymentAttempt
        today = max(timezone.localdate(), self.invoice.period_end + timedelta(days=1))
        initial = Invoice.objects.create(member=self.member, payer=self.user,
            description="One-day sandbox fixture", period_start=today, period_end=today,
            due_date=today, amount=Decimal("1.00"))
        source = PaymentAttempt.objects.create(invoice=initial, environment="sandbox",
            merchant="test-merchant", state="settled", gateway_id="789")
        agreement = offer_autopay(self.member, source, today + timedelta(days=1), self.user)
        self.assertEqual(agreement.start_date, today + timedelta(days=1))
        self.assertEqual(agreement.amount, self.member.plan.membership_price)
        with patch.object(AuthorizeNetClient, "transaction_details", return_value=self.tx(source,
                transId="789", authAmount="1.00", settleAmount="1.00")), \
             patch.object(AuthorizeNetClient, "profile_from_transaction", return_value=("11", "22")), \
             patch.object(AuthorizeNetClient, "create_subscription", return_value="short-subscription"):
            self.assertEqual(activate_autopay(agreement.pk, self.user).state, "active")

    def test_declined_recurring_occurrence_is_not_a_paid_renewal(self):
        agreement = self.offer()
        agreement.subscription_id, agreement.state = "33", "active"
        agreement.save()
        tx = self.tx(self.attempt, transId="987", order={},
            subscription={"id": "33", "payNum": 1}, transactionStatus="declined", responseCode="2")
        for _ in range(2):
            result = apply_transaction(tx, "sandbox", "test-merchant")
            self.assertEqual(result.state, "declined")
        self.assertEqual(Invoice.objects.filter(agreement=agreement).count(), 1)

    def test_other_payer_cannot_consent(self):
        agreement = self.offer()
        with self.assertRaises(PermissionDenied):
            activate_autopay(agreement.pk, self.other)

    def test_consent_activation_replay(self):
        agreement = self.offer()
        with patch.object(AuthorizeNetClient, "transaction_details", return_value=self.tx(self.attempt)), \
             patch.object(AuthorizeNetClient, "profile_from_transaction", return_value=("11", "22")) as profile, \
             patch.object(AuthorizeNetClient, "create_subscription", return_value="33") as create:
            result = activate_autopay(agreement.pk, self.user)
            activate_autopay(agreement.pk, self.user)
        self.assertEqual(result.state, "active")
        self.assertIsNotNone(result.consent_at)
        self.assertIn("$120.00", result.consent_text)
        create.assert_called_once()
        profile.assert_called_once()

    def test_subscription_timeout_never_resubmits(self):
        agreement = self.offer()
        with patch.object(AuthorizeNetClient, "transaction_details", return_value=self.tx(self.attempt)), \
             patch.object(AuthorizeNetClient, "profile_from_transaction", return_value=("11", "22")), \
             patch.object(AuthorizeNetClient, "create_subscription", side_effect=TimeoutError) as create:
            result = activate_autopay(agreement.pk, self.user)
            activate_autopay(agreement.pk, self.user)
        self.assertEqual(result.state, "unknown")
        create.assert_called_once()

    def test_preparation_failure_allows_payer_retry(self):
        agreement = self.offer()
        with patch.object(AuthorizeNetClient, "transaction_details", side_effect=TimeoutError), \
             patch.object(AuthorizeNetClient, "create_subscription") as create:
            result = activate_autopay(agreement.pk, self.user)
        self.assertEqual(result.state, "activation_failed")
        create.assert_not_called()
        with patch.object(AuthorizeNetClient, "transaction_details", return_value=self.tx(self.attempt)), \
             patch.object(AuthorizeNetClient, "profile_from_transaction", return_value=("11", "22")), \
             patch.object(AuthorizeNetClient, "create_subscription", return_value="33") as create:
            self.assertEqual(activate_autopay(agreement.pk, self.user).state, "active")
        create.assert_called_once()

    def recovery_fixture(self):
        agreement = self.offer()
        agreement.state = "unknown"
        agreement.consent_at = timezone.now()
        agreement.customer_profile_id, agreement.payment_profile_id = "11", "22"
        agreement.save()
        return agreement, {"name": agreement.reference, "amount": "120.00", "status": "active",
            "paymentSchedule": {"startDate": agreement.start_date.isoformat(), "interval": {"length": 1, "unit": "months"},
                                "totalOccurrences": 9999, "trialOccurrences": 0},
            "profile": {"customerProfileId": "11", "customerPaymentProfileId": "22"}}

    def test_rejected_schema_is_retryable_but_duplicate_is_unknown(self):
        from api.authorize_net import GatewayRejected
        agreement = self.offer()
        for code, expected in [("E00003", "activation_failed"), ("E00040", "activation_failed"), ("E00039", "unknown")]:
            with patch.object(AuthorizeNetClient, "transaction_details", return_value=self.tx(self.attempt)), \
                 patch.object(AuthorizeNetClient, "profile_from_transaction", return_value=("11", "22")), \
                 patch.object(AuthorizeNetClient, "create_subscription", side_effect=GatewayRejected(
                     [{"code": code, "text": "PRIVATE GATEWAY CONTENT"}])):
                with self.assertLogs("payments.recurring", level="WARNING") as logs:
                    self.assertEqual(activate_autopay(agreement.pk, self.user).state, expected)
                self.assertIn(code, str(logs.output))
                self.assertNotIn("PRIVATE GATEWAY CONTENT", str(logs.output))

    def test_recovery_lookup_failure_keeps_unknown(self):
        agreement, _ = self.recovery_fixture()
        with patch.object(AuthorizeNetClient, "subscription", side_effect=TimeoutError):
            with self.assertRaisesMessage(ValidationError, "Nothing was resubmitted"):
                recover_autopay(agreement.pk, "33", self.user)
        agreement.refresh_from_db()
        self.assertEqual(agreement.state, "unknown")

    def test_recovery_links_verified_subscription_without_creation(self):
        agreement, remote = self.recovery_fixture()
        with patch.object(AuthorizeNetClient, "subscription", return_value=remote), \
             patch.object(AuthorizeNetClient, "create_subscription") as create:
            result = recover_autopay(agreement.pk, "33", self.user)
            self.assertEqual(result.state, "active")
            self.assertEqual(result.subscription_id, "33")
            with self.assertRaises(ValidationError):
                recover_autopay(agreement.pk, "33", self.user)
        create.assert_not_called()

    def test_recovery_rejects_wrong_schedule_and_nonstaff(self):
        agreement, remote = self.recovery_fixture()
        with self.assertRaises(PermissionDenied):
            recover_autopay(agreement.pk, "33", self.other)
        remote["paymentSchedule"]["interval"]["unit"] = "days"
        with patch.object(AuthorizeNetClient, "subscription", return_value=remote):
            with self.assertRaises(ValidationError):
                recover_autopay(agreement.pk, "33", self.user)
        agreement.refresh_from_db()
        self.assertEqual(agreement.state, "unknown")
        self.assertEqual(agreement.subscription_id, "")

    def test_recovery_honors_cancellation_during_gateway_lookup(self):
        agreement, remote = self.recovery_fixture()
        def lookup(identity):
            cancel_autopay(agreement.pk, self.user)
            return remote
        with patch.object(AuthorizeNetClient, "subscription", side_effect=lookup), \
             patch.object(AuthorizeNetClient, "cancel_subscription") as cancel:
            self.assertEqual(recover_autopay(agreement.pk, "33", self.user).state, "cancelled")
        cancel.assert_called_once_with("33")

    def test_unknown_page_explains_outcome_and_staff_recovery(self):
        from django.urls import reverse
        agreement, _ = self.recovery_fixture()
        self.client.force_login(self.user)
        response = self.client.get(reverse("payments:autopay", args=[agreement.pk]))
        self.assertContains(response, "Do not submit another enrollment")
        self.assertContains(response, "Verify and recover existing subscription")
        self.assertNotContains(response, 'value="activate"')

    def test_cancel_requires_gateway_confirmation(self):
        agreement = self.offer()
        agreement.subscription_id, agreement.state = "33", "active"
        agreement.save()
        with patch.object(AuthorizeNetClient, "cancel_subscription", side_effect=TimeoutError):
            result = cancel_autopay(agreement.pk, self.user)
        self.assertEqual(result.state, "cancel_requested")
        self.assertIsNotNone(result.revoked_at)

    def test_arb_occurrence_creates_one_invoice_and_no_pay_now(self):
        agreement = self.offer()
        agreement.subscription_id, agreement.state = "33", "active"
        agreement.save()
        tx = self.tx(self.attempt, transId="456", order={}, subscription={"id": "33", "payNum": 1})
        for _ in range(2):
            result = apply_transaction(tx, "sandbox", "test-merchant")
            self.assertEqual(result.state, "settled")
        self.assertEqual(Invoice.objects.filter(agreement=agreement).count(), 1)

    def test_overlapping_autopay_is_rejected(self):
        self.offer()
        with self.assertRaises(ValidationError):
            self.offer()

    def test_refund_reservation_and_replay(self):
        key = uuid.uuid4()
        data = {"kind": "refund", "amount": Decimal("60"), "reason": "Member requested"}
        with patch.object(AuthorizeNetClient, "transaction_details", return_value=self.tx(self.attempt)), \
             patch.object(AuthorizeNetClient, "refund_or_void", return_value="456") as refund:
            operation = request_operation(self.attempt, data, self.user, key)
            request_operation(self.attempt, data, self.user, key)
            with self.assertRaises(ValidationError):
                request_operation(self.attempt, data, self.user, uuid.uuid4())
        refund.assert_called_once()
        self.assertEqual(operation.state, "submitted")
        result = apply_transaction({"transId": "456", "refTransId": "123", "settleAmount": "60.00",
                                    "transactionStatus": "refundSettledSuccessfully"}, "sandbox", "test-merchant")
        operation.refresh_from_db()
        self.assertEqual(operation.state, "completed")
        self.assertEqual(result.state, "settled")  # original sale is preserved

    def test_refund_adapter_preserves_gateway_schema_order(self):
        operation = PaymentOperation.objects.create(attempt=self.attempt, actor=self.user,
            kind="refund", amount=1, reason="Schema test")
        original = {"payment": {"creditCard": {"cardNumber": "XXXX1111"}}}
        with patch.object(AuthorizeNetClient, "operation", return_value={
                "transactionResponse": {"responseCode": "1", "transId": "456"}}) as send:
            self.assertEqual(AuthorizeNetClient().refund_or_void(operation, original), "456")
        request = send.call_args.args[1]["transactionRequest"]
        self.assertEqual(list(request), ["transactionType", "amount", "payment", "refTransId"])
        self.assertEqual(request["payment"]["creditCard"]["cardNumber"], "1111")

    def test_unknown_refund_blocks_retry(self):
        data = {"kind": "refund", "amount": Decimal("60"), "reason": "Requested"}
        with patch.object(AuthorizeNetClient, "transaction_details", return_value=self.tx(self.attempt)), \
             patch.object(AuthorizeNetClient, "refund_or_void", side_effect=TimeoutError):
            operation = request_operation(self.attempt, data, self.user, uuid.uuid4())
        self.assertEqual(operation.state, "unknown")
        with self.assertRaises(ValidationError):
            request_operation(self.attempt, data, self.user, uuid.uuid4())

    def test_refund_cannot_exceed_original(self):
        with self.assertRaises(ValidationError):
            request_operation(self.attempt, {"kind": "refund", "amount": 121, "reason": "Requested"}, self.user, uuid.uuid4())

    def test_refunds_require_permission(self):
        with self.assertRaises(PermissionDenied):
            request_operation(self.attempt, {"kind": "refund", "amount": 20, "reason": "Requested"}, self.other, uuid.uuid4())

    def test_completed_refund_reduces_net_billing_once(self):
        from crm.services.billing import get_billing_summary
        self.attempt.environment = "production"
        self.attempt.save()
        apply_transaction(self.tx(self.attempt), "production", "test-merchant")
        operation = PaymentOperation.objects.create(attempt=self.attempt, actor=self.user, kind="refund", amount=30,
            reason="Adjustment", state="submitted", gateway_id="456")
        tx = {"transId": "456", "refTransId": "123", "settleAmount": "30.00", "transactionStatus": "refundSettledSuccessfully"}
        apply_transaction(tx, "production", "test-merchant")
        apply_transaction(tx, "production", "test-merchant")
        summary = get_billing_summary()
        self.assertEqual(summary["payment_history_total"], "$90.00")
        operation.refresh_from_db()
        self.assertEqual(operation.state, "completed")

    def test_member_and_monthly_reports_deduct_only_completed_production_refunds(self):
        from crm.transaction_dashboard import transaction_dashboard_metrics
        from django.urls import reverse
        self.attempt.environment = "production"
        self.attempt.save()
        apply_transaction(self.tx(self.attempt), "production", "test-merchant")
        refund = PaymentOperation.objects.create(attempt=self.attempt, actor=self.user,
            kind="refund", amount=30, reason="Adjustment", state="submitted", gateway_id="456")
        self.client.force_login(self.user)
        url = reverse('viewMember', args=[self.member.pk])
        self.assertEqual(self.client.get(url).context['payments_ytd_total'], Decimal('120'))
        self.assertEqual(transaction_dashboard_metrics()['monthly_revenue'][-1]['total'], 120)
        tx = {"transId": "456", "refTransId": "123", "settleAmount": "30.00",
              "transactionStatus": "refundSettledSuccessfully"}
        apply_transaction(tx, "production", "test-merchant")
        apply_transaction(tx, "production", "test-merchant")
        self.assertEqual(self.client.get(url).context['payments_ytd_total'], Decimal('90'))
        metrics = transaction_dashboard_metrics()
        self.assertEqual(metrics['monthly_revenue'][-1]['total'], 90)
        self.assertEqual(metrics['gross_revenue'], Decimal('120'))
        # Sandbox operations must never reduce production reports.
        self.attempt.environment = "sandbox"
        self.attempt.save()
        self.assertEqual(self.client.get(url).context['payments_ytd_total'], Decimal('120'))
        self.assertEqual(transaction_dashboard_metrics()['monthly_revenue'][-1]['total'], 120)

    def test_void_requires_full_amount(self):
        self.attempt.state = "captured"
        self.attempt.save()
        with self.assertRaises(ValidationError):
            request_operation(self.attempt, {"kind": "void", "amount": 20, "reason": "Cancel"}, self.user, uuid.uuid4())

    def test_mixed_fee_refund_requires_explicit_allocation_and_replay_matches(self):
        Invoice.objects.filter(pk=self.invoice.pk).update(enrollment_amount=50)
        self.attempt = type(self.attempt).objects.select_related('invoice').get(pk=self.attempt.pk)
        data = {'kind': 'refund', 'amount': Decimal('30'), 'reason': 'Requested'}
        with self.assertRaises(ValidationError):
            request_operation(self.attempt, data, self.user, uuid.uuid4())
        data.update(enrollment_refund_amount=Decimal('10'), membership_refund_amount=Decimal('20'))
        key = uuid.uuid4()
        with patch.object(AuthorizeNetClient, 'transaction_details', return_value={'transactionStatus': 'settledSuccessfully'}), \
             patch.object(AuthorizeNetClient, 'refund_or_void', return_value='456') as dispatch:
            operation = request_operation(self.attempt, data, self.user, key)
            self.assertEqual(operation.enrollment_refund_amount, Decimal('10'))
            self.assertEqual(operation.membership_refund_amount, Decimal('20'))
            self.assertEqual(request_operation(self.attempt, data, self.user, key).pk, operation.pk)
            with self.assertRaises(ValidationError):
                request_operation(self.attempt, dict(data, enrollment_refund_amount=15, membership_refund_amount=15), self.user, key)
            dispatch.assert_called_once()
        operation.state = 'completed'
        operation.save()
        with self.assertRaises(ValidationError):
            request_operation(self.attempt, dict(data, amount=45, enrollment_refund_amount=45, membership_refund_amount=0), self.user, uuid.uuid4())

    def test_refund_form_rejects_missing_negative_and_mismatched_allocations(self):
        from .forms import OperationForm
        data = {'kind': 'refund', 'amount': '30', 'reason': 'Requested', 'confirmed': True}
        self.assertFalse(OperationForm(data).is_valid())
        self.assertFalse(OperationForm(dict(data, enrollment_refund_amount='-1', membership_refund_amount='31')).is_valid())
        self.assertFalse(OperationForm(dict(data, enrollment_refund_amount='10', membership_refund_amount='10')).is_valid())
        self.assertTrue(OperationForm(dict(data, enrollment_refund_amount='10', membership_refund_amount='20')).is_valid())
        self.assertTrue(OperationForm(dict(data, kind='void')).is_valid())

    def test_void_completion_keeps_original_identity(self):
        self.attempt.state = "captured"
        self.attempt.save()
        operation = PaymentOperation.objects.create(attempt=self.attempt, actor=self.user, kind="void", amount=120,
            reason="Cancel", state="submitted", gateway_id="123")
        apply_transaction(self.tx(self.attempt, transactionStatus="voided"), "sandbox", "test-merchant")
        self.attempt.refresh_from_db()
        operation.refresh_from_db()
        self.assertEqual(self.attempt.state, "voided")
        self.assertEqual(operation.state, "completed")
