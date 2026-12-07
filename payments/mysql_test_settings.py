"""Opt-in disposable MySQL test lane; never use a production database account."""
import os
from .test_settings import *

MIGRATION_MODULES = {}
DATABASES = {"default": {
    "ENGINE": "django.db.backends.mysql", "NAME": "crm_payments_test_base",
    "USER": os.environ.get("PAYMENT_TEST_DB_USER", ""),
    "PASSWORD": os.environ.get("PAYMENT_TEST_DB_PASSWORD", ""),
    "HOST": os.environ.get("PAYMENT_TEST_DB_HOST", "127.0.0.1"),
    "PORT": os.environ.get("PAYMENT_TEST_DB_PORT", "3306"),
    "TEST": {"NAME": "test_crm_payments_isolated"},
}}
