from .settings import *

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}

class DisableMigrations(object):
    def __contains__(self, item):
        return True
    def __getitem__(self, item):
        return None

MIGRATION_MODULES = DisableMigrations()

# Offline tests must never inherit a live gateway scope from developer settings.
AUTHORIZE_ENVIRONMENT = 'sandbox'
SANDBOX_AUTHORIZE_API_URL = ''
SANDBOX_AUTHORIZE_LOGIN_ID = ''
SANDBOX_AUTHORIZE_TRANSACTION_KEY = ''
SANDBOX_AUTHORIZE_CHECKOUT_ENABLED = False
SANDBOX_AUTHORIZE_AUTOPAY_ENABLED = False
SANDBOX_AUTHORIZE_REFUNDS_ENABLED = False
SANDBOX_AUTHORIZE_PRODUCTION_RELEASE_APPROVED = False
SANDBOX_AUTHORIZE_SIGNATURE_KEY = ''
SANDBOX_AUTHORIZE_PUBLIC_ORIGIN = ''

# Timer regression tests must not publish synthetic events to the live service.
ABLY_API_KEY = ''
