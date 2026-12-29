"""Explicit laptop-only Commons demo profile; never a deployment profile."""

import os

from .dev import *  # noqa: F403
from commons.demo_seed_commons_config import DEMO_AREAS

COMMONS_DEMO_LOCAL = True
MEDIA_ROOT = BASE_DIR.parent / 'media' / 'demo_seed_commons'
MEDIA_URL = '/demo_seed_media/'
ROOT_URLCONF = 'commons.demo_seed_commons_urls'
STORAGES = {**STORAGES, 'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'}}
EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
CELERY_BROKER_URL = 'memory://'
CELERY_RESULT_BACKEND = 'cache+memory://'
CELERY_TASK_ALWAYS_EAGER = False
COMMONS_DEFAULT_AREA = 'portland'
COMMONS_AREAS = DEMO_AREAS

# Explicit, opt-in test checkout configuration from the CTO's local terminal.
# No credential is supplied by fixtures or committed settings. guest_checkout
# refuses live/missing keys before creating an order when COMMONS_DEMO_LOCAL.
STRIPE_SECRET_KEY = os.environ.get('STRIPE_SECRET_KEY', '')
STRIPE_PUBLISHABLE_KEY = os.environ.get('STRIPE_PUBLISHABLE_KEY', '')
STRIPE_CONNECT_WEBHOOK_SECRET = os.environ.get('STRIPE_CONNECT_WEBHOOK_SECRET', '')
BAZAAR_EMAIL_HASH_KEY = os.environ.get('BAZAAR_EMAIL_HASH_KEY', '')
