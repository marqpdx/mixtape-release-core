from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"

    def ready(self):
        from . import security_signals  # noqa: F401 -- register account-status invalidation
        from django.contrib import admin
        from .security_sessions import PrivilegedAdminAuthenticationForm
        admin.site.login_form = PrivilegedAdminAuthenticationForm
        admin.site.login_template = "accounts/privileged_login.html"
