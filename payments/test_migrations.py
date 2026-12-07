from datetime import date
from unittest import skipUnless
from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


@skipUnless(isinstance(settings.MIGRATION_MODULES, dict), "Requires migration-enabled settings")
class PaymentMigrationTests(TransactionTestCase):
    def test_refund_allocation_backfill_does_not_guess_mixed_fee_history(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes('payments')
        previous = [('payments', '0006_invoice_enrollment_amount')]
        try:
            executor.migrate(previous)
            apps = executor.loader.project_state(previous).apps
            user = apps.get_model('crm', 'User').objects.create(username='refund-migration', email='refund@example.invalid')
            member = apps.get_model('crm', 'Member').objects.create(first_name='Refund', last_name='Migration', date_of_birth=date(2000, 1, 1))
            ids = []
            for enrollment in (0, 50):
                invoice = apps.get_model('payments', 'Invoice').objects.create(payer=user, member=member,
                    description='Historical invoice', amount=150, enrollment_amount=enrollment,
                    period_start=date(2030, 1, 1), period_end=date(2030, 1, 31), due_date=date(2030, 1, 1))
                attempt = apps.get_model('payments', 'PaymentAttempt').objects.create(invoice=invoice,
                    environment='production', merchant='test', state='settled')
                operation = apps.get_model('payments', 'PaymentOperation').objects.create(attempt=attempt,
                    actor=user, kind='refund', amount=30, reason='Historical', state='completed')
                ids.append(operation.pk)
            executor = MigrationExecutor(connection)
            executor.migrate(latest)
            operation = executor.loader.project_state(latest).apps.get_model('payments', 'PaymentOperation')
            self.assertEqual(operation.objects.get(pk=ids[0]).enrollment_refund_amount, 0)
            self.assertIsNone(operation.objects.get(pk=ids[1]).enrollment_refund_amount)
        finally:
            MigrationExecutor(connection).migrate(latest)

    def test_existing_invoices_receive_distinct_request_keys(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes("payments")
        try:
            executor.migrate([("payments", "0001_initial")])
            apps = executor.loader.project_state([("payments", "0001_initial")]).apps
            User = apps.get_model("crm", "User")
            Member = apps.get_model("crm", "Member")
            Invoice = apps.get_model("payments", "Invoice")
            user = User.objects.create(username="migration", email="migration@example.com")
            member = Member.objects.create(first_name="Migration", last_name="Test", date_of_birth=date(2000, 1, 1))
            for month in (1, 2):
                Invoice.objects.create(payer=user, member=member, description="Existing invoice", amount="120.00",
                    period_start=date(2030, month, 1), period_end=date(2030, month, 28), due_date=date(2030, month, 1))
            executor = MigrationExecutor(connection)
            executor.migrate(latest)
            Invoice = executor.loader.project_state(latest).apps.get_model("payments", "Invoice")
            keys = list(Invoice.objects.values_list("request_key", flat=True))
            self.assertEqual(len(keys), 2)
            self.assertEqual(len(set(keys)), 2)
            self.assertNotIn(None, keys)
        finally:
            MigrationExecutor(connection).migrate(latest)
