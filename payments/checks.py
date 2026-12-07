import re
from urllib.parse import urlsplit
from django.core.checks import Error, register
from django.core.exceptions import ImproperlyConfigured
from api.authorize_net import AuthorizeNetClient
from .config import settings


@register()
def payment_configuration(app_configs, **kwargs):
    if not (settings.AUTHORIZE_CHECKOUT_ENABLED or settings.AUTHORIZE_AUTOPAY_ENABLED or settings.AUTHORIZE_REFUNDS_ENABLED):
        return []
    try:
        client = AuthorizeNetClient()
        origin = urlsplit(settings.AUTHORIZE_PUBLIC_ORIGIN)
        valid = (client.is_configured and origin.scheme == "https" and origin.netloc
                 and origin.path in {"", "/"} and not origin.query and not origin.fragment and not origin.username
                 and re.fullmatch(r"[0-9a-fA-F]{128}", settings.AUTHORIZE_SIGNATURE_KEY))
        if client.environment == "production" and not settings.AUTHORIZE_PRODUCTION_RELEASE_APPROVED:
            valid = False
    except (ImproperlyConfigured, ValueError):
        valid = False
    return [] if valid else [Error("Enabled checkout requires a matching gateway environment, credentials, HTTPS public origin and 128-hex signature key.", id="payments.E001")]
