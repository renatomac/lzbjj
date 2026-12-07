import json
import httpx
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError
from api.authorize_net import AuthorizeNetClient, GatewayRejected
from payments.config import settings
from payments.checks import payment_configuration


class Command(BaseCommand):
    help = "Report gateway configuration without secrets; optional sandbox-only API authentication test."

    def add_arguments(self, parser):
        parser.add_argument("--sandbox-api", action="store_true", help="Make a read-only authentication request, sandbox only")

    def handle(self, *args, **options):
        report = {"environment": getattr(settings, "AUTHORIZE_ENVIRONMENT", "sandbox"),
                  "credentials_present": bool(settings.AUTHORIZE_LOGIN_ID and settings.AUTHORIZE_TRANSACTION_KEY),
                  "https_origin_present": settings.AUTHORIZE_PUBLIC_ORIGIN.startswith("https://"),
                  "signature_key_present": bool(settings.AUTHORIZE_SIGNATURE_KEY),
                  "checkout_enabled": settings.AUTHORIZE_CHECKOUT_ENABLED, "autopay_enabled": settings.AUTHORIZE_AUTOPAY_ENABLED,
                  "refunds_enabled": settings.AUTHORIZE_REFUNDS_ENABLED,
                  "release_approved": settings.AUTHORIZE_PRODUCTION_RELEASE_APPROVED,
                  "sandbox_browser_evidence": "requires real hosted checkout and signed webhook validation",
                  "mysql_concurrency_evidence": "run payments.test_concurrency against the test database"}
        self.stdout.write(json.dumps(report, indent=2))
        if options["sandbox_api"]:
            if report["environment"] != "sandbox":
                raise CommandError("Sandbox API test refuses non-sandbox configuration. No request sent.")
            try:
                client = AuthorizeNetClient()
                if not client.is_configured:
                    raise CommandError("Sandbox API login ID or transaction key is missing. No request sent.")
                client.operation("authenticateTestRequest", {})
            except CommandError:
                raise
            except ImproperlyConfigured:
                raise CommandError("Sandbox configuration mismatch. Set SANDBOX_AUTHORIZE_API_URL=https://apitest.authorize.net (origin only). No request sent.") from None
            except GatewayRejected as exc:
                raise CommandError(str(exc) + ". Verify the API Login ID and Transaction Key from the sandbox account, not the portal password or Signature Key.") from None
            except httpx.TimeoutException:
                raise CommandError("Sandbox connection timed out. Check network access to apitest.authorize.net.") from None
            except httpx.HTTPStatusError as exc:
                raise CommandError(f"Sandbox returned HTTP {exc.response.status_code}. No response body logged.") from None
            except (httpx.RequestError, OSError):
                raise CommandError("Sandbox connection failed (network, proxy, DNS or TLS). No credential rejection was received.") from None
            except ValueError:
                raise CommandError("Sandbox returned an invalid or unexpected API response. No response body logged.") from None
            except Exception:
                raise CommandError("Sandbox authentication failed; check environment and credentials. No secrets logged.") from None
            self.stdout.write("Sandbox API authentication passed. Hosted checkout and settlement remain unvalidated.")
