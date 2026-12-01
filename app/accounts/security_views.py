"""Explicit challenge/enrollment endpoints; partial login never sets auth cookies."""
from django.contrib.auth import authenticate, get_user_model
from django.db import transaction
from django.middleware.csrf import CsrfViewMiddleware
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import security
from .api.jwt_views import TokenViewBaseWithCookie
from .api.throttles import LoginThrottle
from .security_models import PrivilegedAuthState


def no_store(response):
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    return response


def check_csrf(request):
    # Bearer auth alone does not normally enforce CSRF; restoration also uses a cookie.
    class Check(CsrfViewMiddleware):
        def _reject(self, request, reason):
            return reason
    underlying = request._request
    check = Check(lambda r: None)
    check.process_request(underlying)
    reason = check.process_view(underlying, lambda r: None, (), {})
    if reason:
        raise PermissionDenied("CSRF verification failed.")


def password_user(data):
    identifier = str(data.get("identifier", "")).strip()
    model = get_user_model()
    field = "email__iexact" if "@" in identifier else "username__iexact"
    found = model.objects.filter(**{field: identifier}).first()
    user = authenticate(username=found.username if found else identifier, password=data.get("password", ""))
    if not user or not user.is_active or not security.privileged(user):
        raise AuthenticationFailed("Invalid credentials.")
    return user


class SecurityEndpoint(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [LoginThrottle]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not security.available():
            raise PermissionDenied("Two-factor setup is not enabled.")
        if request.method == "POST":
            check_csrf(request)

    def get_authenticate_header(self, request):
        return "Bearer"

    def handle_exception(self, exc):
        response = super().handle_exception(exc)
        if hasattr(exc, "get_codes") and isinstance(exc.get_codes(), str):
            response.data["code"] = exc.get_codes()
        return response

    def finalize_response(self, request, response, *args, **kwargs):
        return no_store(super().finalize_response(request, response, *args, **kwargs))


class VerifyLogin(SecurityEndpoint):
    def post(self, request):
        payload = security.complete_challenge(
            request.data.get("challenge"), request.data.get("code", ""), request.data.get("method", "totp"),
        )
        return TokenViewBaseWithCookie.success_response(payload)


class BeginEnrollment(SecurityEndpoint):
    def post(self, request):
        raw = request.data.get("challenge")
        if not raw:
            user = password_user(request.data)
            state, _ = PrivilegedAuthState.objects.get_or_create(user=user)
            if state.enabled:
                raise PermissionDenied("Verify your existing factor before replacing it.")
            raw = security.challenge_for(user, "enroll")["challenge"]
        return Response(security.begin_enrollment(raw))


class BeginReplacement(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [LoginThrottle]

    def post(self, request):
        check_csrf(request)
        session, assumption = security.validate_claims(security.claims_from_request(request), request.user)
        if (not session or assumption or not request.user.check_password(request.data.get("password", ""))
                or (timezone.now() - session.verified_at).total_seconds() > 600):
            raise PermissionDenied("Sign in again with your password and factor first.")
        raw = security.challenge_for(request.user, "replace")["challenge"]
        return no_store(Response(security.begin_enrollment(raw)))


class RegenerateRecovery(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [LoginThrottle]

    def post(self, request):
        check_csrf(request)
        session, assumption = security.validate_claims(security.claims_from_request(request), request.user)
        if (not session or assumption or not request.user.check_password(request.data.get("password", ""))
                or (timezone.now() - session.verified_at).total_seconds() > 600):
            raise PermissionDenied("Sign in again with your password and factor first.")
        with transaction.atomic():
            state = PrivilegedAuthState.objects.select_for_update().get(user=request.user)
            security.validate_claims(security.claims_from_request(request), request.user)
            security.invalidate_user(request.user, state)
            codes = security.recovery_codes(request.user)
        return no_store(Response({"recovery_codes": codes, "reauthentication_required": True}))
