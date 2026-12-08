"""Payment flags work even when the deployment's untracked settings lack them."""
import os
from django.conf import settings as django_settings


class PaymentSettings:
    def __init__(self, environment=None):
        self.environment = environment

    def for_environment(self, environment):
        return PaymentSettings(environment)

    def __getattr__(self, name):
        defaults = {"AUTHORIZE_CHECKOUT_ENABLED": False, "AUTHORIZE_PUBLIC_ORIGIN": "", "AUTHORIZE_SIGNATURE_KEY": "",
                    "AUTHORIZE_AUTOPAY_ENABLED": False, "AUTHORIZE_REFUNDS_ENABLED": False,
                    "AUTHORIZE_PRODUCTION_RELEASE_APPROVED": False, "AUTHORIZE_LOGIN_ID": "",
                    "AUTHORIZE_TRANSACTION_KEY": "", "AUTHORIZE_API_URL": ""}
        if name not in defaults:
            return getattr(django_settings, name)
        environment = self.environment or getattr(django_settings, "AUTHORIZE_ENVIRONMENT", "sandbox")
        # Sandbox never falls back to production credentials or collection flags.
        key = "SANDBOX_" + name if environment.lower() == "sandbox" else name
        value = getattr(django_settings, key, os.environ.get(key, defaults[name]))
        return str(value).lower() in {"true", "1", "yes"} if isinstance(defaults[name], bool) else value


settings = PaymentSettings()
