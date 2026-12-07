from django.core.management.base import BaseCommand, CommandError
from django.db.models import F
from api.authorize_net import AuthorizeNetClient
from payments.models import PaymentAttempt, WebhookEvent
from payments.services import apply_transaction
from django.utils import timezone
from datetime import timedelta


class Command(BaseCommand):
    help = "Reprocess durable webhook inbox and refresh known checkout transactions (no charges)."

    def add_arguments(self, parser):
        parser.add_argument("--transaction-id", help="Recover a specific transaction in the configured merchant/environment")

    def handle(self, *args, **options):
        client = AuthorizeNetClient()
        scope = {"environment": client.environment, "merchant": client.login_id}
        if options.get("transaction_id"):
            result = apply_transaction(client.transaction_details(options["transaction_id"]), **scope)
            if not result:
                raise CommandError("Transaction does not match a checkout in this scope")
            self.stdout.write(f"Reconciled payment attempt {result.pk}: {result.state}")
            return
        processed = failures = 0
        from payments.models import PaymentOperation
        for operation in PaymentOperation.objects.filter(attempt__environment=client.environment,
                attempt__merchant=client.login_id, state="submitted").exclude(gateway_id=""):
            try:
                apply_transaction(client.transaction_details(operation.gateway_id), **scope)
            except Exception:
                failures += 1
        from payments.models import RecurringAgreement
        from payments.recurring import refresh_agreement
        for agreement in RecurringAgreement.objects.filter(**scope).exclude(subscription_id=""):
            try:
                refresh_agreement(agreement, client)
            except Exception:
                failures += 1
        try:
            recent = client.get_transactions_for_date_range(timezone.now() - timedelta(days=7), timezone.now())
            for row in list(client.unsettled_transactions()) + recent:
                reference = row.get("invoiceNumber") or (row.get("order") or {}).get("invoiceNumber")
                subscription_id = str((row.get("subscription") or {}).get("id", row.get("subscriptionId", "")))
                if (PaymentAttempt.objects.filter(**scope, reference=reference).exists()
                        or (subscription_id and RecurringAgreement.objects.filter(**scope, subscription_id=subscription_id).exists())):
                    apply_transaction(client.transaction_details(row["transId"]), **scope)
        except Exception:
            failures += 1
        for event in WebhookEvent.objects.filter(**scope, processed=False).order_by("attempts", "created_at")[:500]:
            try:
                if event.gateway_id:
                    tx = client.transaction_details(event.gateway_id)
                    apply_transaction(tx, **scope)
                event.processed = True
                event.save(update_fields=["processed"])
                processed += 1
            except Exception:
                failures += 1
            finally:
                WebhookEvent.objects.filter(pk=event.pk).update(attempts=F("attempts") + 1)
        for attempt in PaymentAttempt.objects.filter(**scope).exclude(gateway_id="").exclude(state__in=["declined", "voided"]).iterator():
            try:
                apply_transaction(client.transaction_details(attempt.gateway_id), **scope)
            except Exception:
                failures += 1
        self.stdout.write(f"Processed {processed} inbox items; {failures} lookups require retry.")
        if failures:
            raise CommandError("Some gateway lookups failed; durable work remains available for retry.")
