"""Explicit laptop-only Commons demo profile; never a deployment profile."""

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
