from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run the sandbox-only authentication preflight without exposing credentials."

    def handle(self, *args, **options):
        call_command("payment_preflight", sandbox_api=True, stdout=self.stdout)
