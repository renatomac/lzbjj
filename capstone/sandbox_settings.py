"""Interactive Authorize.net sandbox, isolated from the operational CRM database.

Uses real SANDBOX_AUTHORIZE_* credentials, unlike payments.test_settings (mocks).
Temporary URL and database live under ignored .local/payment-sandbox/.
"""
from .settings import *
from pathlib import Path
from urllib.parse import urlsplit
from django.core.exceptions import ImproperlyConfigured

SANDBOX_DIRECTORY = BASE_DIR / '.local' / 'payment-sandbox'
secret_file = SANDBOX_DIRECTORY / 'django-secret.txt'
if not secret_file.exists():
    raise ImproperlyConfigured('Initialize .local/payment-sandbox/django-secret.txt before starting sandbox.')
SECRET_KEY = secret_file.read_text().strip()
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': SANDBOX_DIRECTORY / 'sandbox.sqlite3'}}
# Existing notifications migration uses MySQL-specific SQL. This is a local demo,
# not the production-engine migration/concurrency validation lane.
MIGRATION_MODULES = {'crm_notifications': None}
DEBUG = False
AUTHORIZE_ENVIRONMENT = 'sandbox'
SANDBOX_AUTHORIZE_API_URL = 'https://apitest.authorize.net'
origin_file = SANDBOX_DIRECTORY / 'origin.txt'
SANDBOX_AUTHORIZE_PUBLIC_ORIGIN = origin_file.read_text().strip() if origin_file.exists() else ''
hostname = urlsplit(SANDBOX_AUTHORIZE_PUBLIC_ORIGIN).hostname
ALLOWED_HOSTS = ['localhost', '127.0.0.1'] + ([hostname] if hostname else [])
CSRF_TRUSTED_ORIGINS = [SANDBOX_AUTHORIZE_PUBLIC_ORIGIN] if hostname else []
SANDBOX_AUTHORIZE_CHECKOUT_ENABLED = bool(hostname)
SANDBOX_AUTHORIZE_AUTOPAY_ENABLED = True
SANDBOX_AUTHORIZE_REFUNDS_ENABLED = False
AUTHORIZE_PRODUCTION_RELEASE_APPROVED = False
SANDBOX_AUTHORIZE_PRODUCTION_RELEASE_APPROVED = False
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_NAME = 'sandbox_sessionid'
CSRF_COOKIE_NAME = 'sandbox_csrftoken'
LOGIN_URL = '/login'
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
CHANNEL_LAYERS = {'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}}
MEDIA_ROOT = SANDBOX_DIRECTORY / 'media'
# Do not let this demo use the operational CRM's cloud integrations.
AWS_ACCESS_KEY_ID = ''
AWS_SECRET_ACCESS_KEY = ''
AWS_STORAGE_BUCKET = ''


