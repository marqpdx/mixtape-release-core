"""Session-bound impersonation with absolute expiry and cookie-bound restoration."""
import secrets
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import security
from .models import ImpersonationAuditLog
from .security_models import AssumptionSession, PrivilegedAuthState, VerifiedAuthSession
from .security_views import check_csrf, no_store
from .api.jwt_views import TokenViewBaseWithCookie
from .api.throttles import AssumeUserThrottle


class StartAssumption(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [AssumeUserThrottle]

    def post(self, request):
        check_csrf(request)
        claims = security.claims_from_request(request)
        actor = request.user
        with transaction.atomic():
            # State -> verified session -> assumption is the common mutation lock order.
            PrivilegedAuthState.objects.select_for_update().filter(user=actor).first()
            if claims.get("auth_sid"):
                VerifiedAuthSession.objects.select_for_update().filter(pk=claims["auth_sid"]).first()
            session, existing = security.validate_claims(claims, actor)
            if (not actor.is_superuser or not session or existing
                    or (timezone.now() - session.verified_at).total_seconds() > 600):
                raise PermissionDenied("Sign in again with your password and second factor before assuming a member.")
            target = get_user_model().objects.filter(username=request.data.get("username"), is_active=True).first()
            if not target or target.pk == actor.pk or security.privileged(target):
                raise ValidationError("Choose an active, non-privileged member.")
            if AssumptionSession.objects.filter(actor_session=session, ended_at__isnull=True, expires_at__gt=timezone.now()).exists():
                raise PermissionDenied("Exit your existing assumption first.")
            request.session.cycle_key()
            browser = secrets.token_urlsafe(32)
            request.session[security.BROWSER_BINDING_KEY] = browser
            audit = ImpersonationAuditLog.objects.create(
                actor=actor, target=target, started_at=timezone.now(),
                session_key=request.session.session_key or "", ip_address=request.META.get("REMOTE_ADDR"),
            )
            assumption = AssumptionSession.objects.create(
                actor_session=session, target=target,
                expires_at=min(session.expires_at, timezone.now() + timedelta(hours=1)),
                browser_binding=security.digest(browser), audit=audit,
            )
            # Preserve existing identity metadata until clients consume explicit session fields.
            request.session["impersonation_original_user_id"] = str(actor.pk)
            request.session["impersonation_target_user_id"] = str(target.pk)
            request.session["impersonation_started_at"] = assumption.started_at.isoformat()
            result = security.token_pair(target, session, assumption)
        return no_store(TokenViewBaseWithCookie.success_response(result))


class EndAssumption(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [AssumeUserThrottle]

    def post(self, request):
        check_csrf(request)
        claims = security.claims_from_request(request)
        if not claims.get("assume_sid"):
            raise PermissionDenied("No active assumption.")
        with transaction.atomic():
            initial = AssumptionSession.objects.select_related("actor_session").get(pk=claims["assume_sid"])
            PrivilegedAuthState.objects.select_for_update().get(user_id=initial.actor_session.user_id)
            VerifiedAuthSession.objects.select_for_update().get(pk=initial.actor_session_id)
            row = AssumptionSession.objects.select_for_update().get(pk=initial.pk)
            session, active = security.validate_claims(claims, request.user)
            binding = request.session.get(security.BROWSER_BINDING_KEY, "")
            if not active or not secrets.compare_digest(row.browser_binding, security.digest(binding)):
                raise PermissionDenied("Assumption browser session mismatch.")
            security.end_assumption(row, "exit")
            for key in (security.BROWSER_BINDING_KEY, "impersonation_original_user_id",
                        "impersonation_target_user_id", "impersonation_started_at"):
                request.session.pop(key, None)
            request.session.cycle_key()
            result = security.token_pair(session.user, session)
        return no_store(TokenViewBaseWithCookie.success_response(result))
