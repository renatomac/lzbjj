from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from api.authorize_net import AuthorizeNetClient
from payments.models import PaymentOperation, RecurringAgreement
from payments.services import apply_transaction, money
from payments.recurring import refresh_agreement


class Command(BaseCommand):
    help = "Link an operator-investigated unknown outcome to verified gateway evidence; never resubmits a charge."

    def add_arguments(self, parser):
        parser.add_argument("kind", choices=["refund", "void", "subscription"])
        parser.add_argument("local_id")
        parser.add_argument("gateway_id")

    def handle(self, *args, **options):
        client = AuthorizeNetClient()
        scope = dict(environment=client.environment, merchant=client.login_id)
        identity = options["gateway_id"]
        if not identity.isdigit() or identity == "0":
            raise CommandError("Invalid gateway identity")
        if options["kind"] == "subscription":
            remote = client.subscription(identity)
            with transaction.atomic():
                item = RecurringAgreement.objects.select_for_update().get(pk=options["local_id"], **scope)
                schedule = remote.get("paymentSchedule") or {}
                profile = remote.get("profile") or {}
                if (remote.get("name") != item.reference or money(remote.get("amount")) != item.amount
                        or str(schedule.get("startDate", ""))[:10] != item.start_date.isoformat()
                        or str((schedule.get("interval") or {}).get("length")) != "1"
                        or (schedule.get("interval") or {}).get("unit") != "months"
                        or str(schedule.get("totalOccurrences")) != "9999"
                        or str(schedule.get("trialOccurrences", 0)) != "0"
                        or not item.consent_at
                        or str(profile.get("customerProfileId")) != item.customer_profile_id
                        or str(profile.get("customerPaymentProfileId")) != item.payment_profile_id):
                    raise CommandError("Subscription evidence does not match the recorded agreement")
                if item.subscription_id and item.subscription_id != identity:
                    raise CommandError("Agreement already has a different subscription identity")
                if RecurringAgreement.objects.filter(**scope, subscription_id=identity).exclude(pk=item.pk).exists():
                    raise CommandError("Subscription is already linked elsewhere")
                item.subscription_id = identity
                item.save(update_fields=["subscription_id"])
            # Refresh may send a cancellation only if the payer already revoked consent.
            refresh_agreement(item, client)
        else:
            remote = client.transaction_details(identity)
            with transaction.atomic():
                item = PaymentOperation.objects.select_for_update().select_related("attempt").get(pk=options["local_id"],
                    kind=options["kind"], attempt__environment=scope["environment"], attempt__merchant=scope["merchant"])
                valid = (identity == item.attempt.gateway_id) if item.kind == "void" else (
                    str(remote.get("refTransId")) == item.attempt.gateway_id
                    and money(remote.get("settleAmount") or remote.get("authAmount")) == item.amount
                    and remote.get("transactionType") == "refundTransaction")
                if not valid or (item.gateway_id and item.gateway_id != identity):
                    raise CommandError("Transaction evidence does not match the operation")
                if PaymentOperation.objects.filter(gateway_id=identity, attempt__environment=scope["environment"],
                    attempt__merchant=scope["merchant"]).exclude(pk=item.pk).exists():
                    raise CommandError("Gateway operation is already linked elsewhere")
                item.gateway_id, item.state = identity, "submitted"
                item.save(update_fields=["gateway_id", "state"])
            apply_transaction(remote, **scope)
        self.stdout.write("Verified gateway identity linked. Review the refreshed local state; no charge was resubmitted.")
