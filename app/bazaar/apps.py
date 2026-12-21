from django.apps import AppConfig


class BazaarConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'bazaar'

    def ready(self):
        from bazaar import signals  # noqa: F401
