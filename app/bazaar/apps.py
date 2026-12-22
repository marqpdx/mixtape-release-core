from django.apps import AppConfig


class BazaarConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'bazaar'

    def ready(self):
        from bazaar import signals  # noqa: F401
        from django.apps import apps
        if apps.is_installed('commons'):
            from commons.read import register_offering_reader
            from bazaar.read import offering_for_asset
            register_offering_reader(offering_for_asset)
