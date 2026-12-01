"""Bind privileged OAuth authorization codes and token families to verified sessions."""
from contextvars import ContextVar
from django.db import transaction
from oauth2_provider.oauth2_validators import OAuth2Validator
from oauthlib.oauth2.rfc6749.errors import AccessDeniedError
from rest_framework.exceptions import APIException

from . import security
from .security_models import OAuthCredentialBinding, VerifiedAuthSession

current_verified_session = ContextVar("current_verified_auth_session", default=None)


def session_for(user, sid):
    if not sid:
        raise security.fail()
    session = VerifiedAuthSession.objects.get(pk=sid)
    security.validate_claims({"auth_sid": str(session.pk), "auth_epoch": session.epoch}, user)
    return session


def binding_for(kind, value, user):
    binding = OAuthCredentialBinding.objects.filter(kind=kind, digest=security.digest(value)).first()
    if binding:
        return session_for(user, binding.session_id)
    if security.enforced(user):
        raise security.fail()
    return None


class VerifiedOAuth2Validator(OAuth2Validator):
    def validate_user(self, username, password, client, request, *args, **kwargs):
        valid = super().validate_user(username, password, client, request, *args, **kwargs)
        # Resource-owner-password grants cannot perform the second-factor ceremony.
        return valid and not security.enforced(request.user)

    def save_authorization_code(self, client_id, code, request, *args, **kwargs):
        session = None
        if security.enforced(request.user):
            try:
                session = session_for(request.user, current_verified_session.get())
            except (APIException, VerifiedAuthSession.DoesNotExist, ValueError):
                raise AccessDeniedError() from None
        with transaction.atomic():
            super().save_authorization_code(client_id, code, request, *args, **kwargs)
            if session:
                OAuthCredentialBinding.objects.create(kind="code", digest=security.digest(code["code"]), session=session)

    def validate_code(self, client_id, code, client, request, *args, **kwargs):
        valid = super().validate_code(client_id, code, client, request, *args, **kwargs)
        if valid and request.user:
            try:
                request.security_session = binding_for("code", code, request.user)
            except (APIException, OAuthCredentialBinding.DoesNotExist, VerifiedAuthSession.DoesNotExist, ValueError):
                return False
        return valid

    def validate_refresh_token(self, refresh_token, client, request, *args, **kwargs):
        valid = super().validate_refresh_token(refresh_token, client, request, *args, **kwargs)
        if valid and request.user:
            try:
                request.security_session = binding_for("refresh", refresh_token, request.user)
            except (APIException, OAuthCredentialBinding.DoesNotExist, VerifiedAuthSession.DoesNotExist, ValueError):
                return False
        return valid

    def save_bearer_token(self, token, request, *args, **kwargs):
        session = None
        if request.user and (security.enforced(request.user) or getattr(request, "security_session", None)):
            session = getattr(request, "security_session", None)
            try:
                session = session_for(request.user, session.pk if session else current_verified_session.get())
            except (APIException, VerifiedAuthSession.DoesNotExist, ValueError):
                raise AccessDeniedError() from None
            token["expires_in"] = min(token.get("expires_in", 3600), max(0, int(
                (session.expires_at - security.timezone.now()).total_seconds())))
        with transaction.atomic():
            super().save_bearer_token(token, request, *args, **kwargs)
            if session:
                for kind, key in (("access", "access_token"), ("refresh", "refresh_token")):
                    if token.get(key):
                        OAuthCredentialBinding.objects.update_or_create(
                            kind=kind, digest=security.digest(token[key]), defaults={"session": session},
                        )

    def validate_bearer_token(self, token, scopes, request):
        valid = super().validate_bearer_token(token, scopes, request)
        if valid and request.user:
            try:
                binding_for("access", token, request.user)
            except (APIException, OAuthCredentialBinding.DoesNotExist, VerifiedAuthSession.DoesNotExist, ValueError):
                return False
        return valid
