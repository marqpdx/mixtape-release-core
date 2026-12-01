"""OTP-aware Django forms plus epoch enforcement on privileged Django sessions."""
from django import forms
from django.core.exceptions import ValidationError as DjangoValidationError
from django.contrib.auth import logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.signals import user_logged_in
from django.http import HttpResponseRedirect, HttpResponseForbidden
from django.utils.http import url_has_allowed_host_and_scheme
from urllib.parse import urlencode

from . import security


class PrivilegedAuthenticationForm(AuthenticationForm):
    verification_code = forms.CharField(required=False, max_length=128, strip=True,
        widget=forms.TextInput(attrs={"autocomplete": "one-time-code"}))
    verification_method = forms.ChoiceField(required=False, choices=(("totp", "Authenticator"), ("recovery", "Recovery code")))

    def clean(self):
        cleaned = super().clean()
        user = self.get_user()
        if user and security.enforced(user):
            challenge = security.challenge_for(user)
            if challenge["enrollment_required"]:
                raise forms.ValidationError("Enroll using the Crossroads app before signing in here.")
            try:
                result = security.complete_challenge(
                    challenge["challenge"], cleaned.get("verification_code", ""),
                    cleaned.get("verification_method") or "totp", mint=False,
                )
            except Exception as exc:
                from rest_framework.exceptions import APIException
                if not isinstance(exc, APIException):
                    raise
                raise forms.ValidationError("Verification failed. Retry with a current code.") from None
            user._security_session = result["session"]
            user.otp_device = result["device"]
        return cleaned


class PrivilegedAdminAuthenticationForm(PrivilegedAuthenticationForm, AdminAuthenticationForm):
    """Preserve admin staff checks as well as second-factor verification."""


def record_verified_login(sender, request, user, **kwargs):
    session = getattr(user, "_security_session", None)
    if session:
        request.session[security.DJANGO_SESSION_KEY] = str(session.pk)


user_logged_in.connect(record_verified_login, dispatch_uid="accounts.verified_login", weak=False)


class PrivilegedSessionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user and user.is_authenticated and security.enforced(user):
            sid = request.session.get(security.DJANGO_SESSION_KEY)
            from .security_models import VerifiedAuthSession
            try:
                session = VerifiedAuthSession.objects.filter(pk=sid).first() if sid else None
            except (DjangoValidationError, ValueError, TypeError):
                session = None
            claims = {"auth_sid": str(session.pk), "auth_epoch": session.epoch} if session else {}
            try:
                security.validate_claims(claims, user)
            except Exception as exc:
                from rest_framework.exceptions import APIException
                if not isinstance(exc, APIException):
                    raise
                logout(request)
                if request.path.startswith(("/admin/", "/oauth/authorize")):
                    return HttpResponseRedirect("/api-auth/login/?" + urlencode({"next": request.get_full_path()}))
        if security.available() and request.session.get(security.BROWSER_BINDING_KEY) and request.path.startswith(("/admin/", "/oauth/")):
            return HttpResponseForbidden("Exit assumption before using privileged browser credentials.")
        from .security_oauth import current_verified_session
        marker = current_verified_session.set(request.session.get(security.DJANGO_SESSION_KEY))
        try:
            return self.get_response(request)
        finally:
            current_verified_session.reset(marker)
