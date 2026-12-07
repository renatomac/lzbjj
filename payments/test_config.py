from unittest.mock import patch, Mock
from io import StringIO
import httpx
from django.core.management import call_command, CommandError
from django.test import SimpleTestCase, override_settings
from api.authorize_net import AuthorizeNetClient, GatewayRejected
from .config import settings


@override_settings(AUTHORIZE_ENVIRONMENT="sandbox", AUTHORIZE_LOGIN_ID="production-login",
    AUTHORIZE_TRANSACTION_KEY="production-key", AUTHORIZE_API_URL="https://api.authorize.net",
    AUTHORIZE_SIGNATURE_KEY="production-signature", AUTHORIZE_CHECKOUT_ENABLED=True,
    SANDBOX_AUTHORIZE_LOGIN_ID="sandbox-login", SANDBOX_AUTHORIZE_TRANSACTION_KEY="sandbox-key",
    SANDBOX_AUTHORIZE_API_URL="https://apitest.authorize.net", SANDBOX_AUTHORIZE_SIGNATURE_KEY="sandbox-signature",
    SANDBOX_AUTHORIZE_CHECKOUT_ENABLED=False)
class GatewayScopeTests(SimpleTestCase):
    def test_sandbox_selects_only_sandbox_values(self):
        client = AuthorizeNetClient()
        self.assertEqual(client.login_id, "sandbox-login")
        self.assertEqual(client.transaction_key, "sandbox-key")
        self.assertEqual(client.base_url, "https://apitest.authorize.net")
        self.assertEqual(settings.AUTHORIZE_SIGNATURE_KEY, "sandbox-signature")
        self.assertFalse(settings.AUTHORIZE_CHECKOUT_ENABLED)

    @override_settings(SANDBOX_AUTHORIZE_LOGIN_ID="", SANDBOX_AUTHORIZE_TRANSACTION_KEY="")
    def test_empty_sandbox_credentials_do_not_use_production(self):
        self.assertFalse(AuthorizeNetClient().is_configured)

    def test_explicit_production_client_uses_production_scope(self):
        client = AuthorizeNetClient(environment="production")
        self.assertEqual(client.login_id, "production-login")
        self.assertEqual(client.transaction_key, "production-key")
        self.assertEqual(client.base_url, "https://api.authorize.net")

    def test_sandbox_request_contains_only_sandbox_authentication(self):
        with patch.object(AuthorizeNetClient, "_post_json", return_value={}) as post:
            AuthorizeNetClient().operation("authenticateTestRequest", {})
        auth = post.call_args.args[0]["authenticateTestRequest"]["merchantAuthentication"]
        self.assertEqual(auth, {"name": "sandbox-login", "transactionKey": "sandbox-key"})

    def test_gateway_rejection_exposes_code_not_payload(self):
        response = Mock(status_code=200)
        response.json.return_value = {"messages": {"resultCode": "Error", "message": [
            {"code": "E00007", "text": "SENSITIVE-GATEWAY-TEXT"},
            {"code": "SENSITIVE-CODE", "text": "secret"}]}}
        with patch("api.authorize_net.httpx.post", return_value=response):
            with self.assertRaises(GatewayRejected) as caught:
                AuthorizeNetClient().operation("authenticateTestRequest", {})
        self.assertEqual(caught.exception.codes, ("E00007",))
        self.assertNotIn("SENSITIVE", str(caught.exception))

    @override_settings(SANDBOX_AUTHORIZE_API_URL="https://wrong.example")
    def test_preflight_reports_host_mismatch_without_network(self):
        with patch("api.authorize_net.httpx.post") as post:
            with self.assertRaisesMessage(CommandError, "configuration mismatch"):
                call_command("payment_preflight", sandbox_api=True, stdout=StringIO())
            post.assert_not_called()

    def test_preflight_distinguishes_network_failure(self):
        with patch.object(AuthorizeNetClient, "operation", side_effect=httpx.ConnectError("SENSITIVE-DETAIL")):
            with self.assertRaisesMessage(CommandError, "No credential rejection was received") as caught:
                call_command("payment_preflight", sandbox_api=True, stdout=StringIO())
        self.assertNotIn("SENSITIVE", str(caught.exception))

    def test_preflight_success(self):
        output = StringIO()
        with patch.object(AuthorizeNetClient, "operation", return_value={"messages": {"resultCode": "Ok"}}):
            call_command("payment_preflight", sandbox_api=True, stdout=output)
        self.assertIn("Sandbox API authentication passed", output.getvalue())
