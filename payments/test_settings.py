from capstone.test_settings import *

# The historical notifications migration contains MySQL-only SET/PREPARE SQL.
# All other apps, including payments and its CRM dependencies, run real migrations.
MIGRATION_MODULES = {"crm_notifications": None}
SANDBOX_AUTHORIZE_LOGIN_ID = "test-merchant"
SANDBOX_AUTHORIZE_TRANSACTION_KEY = "test-key"
AUTHORIZE_ENVIRONMENT = "sandbox"
SANDBOX_AUTHORIZE_API_URL = ""
SANDBOX_AUTHORIZE_SIGNATURE_KEY = "AB" * 64
SANDBOX_AUTHORIZE_PUBLIC_ORIGIN = "https://academy.example"
SANDBOX_AUTHORIZE_CHECKOUT_ENABLED = True
