"""Central privileged authentication policy. All revocation state is durable."""
import hashlib
import logging
import secrets
from datetime import timedelta
from functools import partial

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core import signing
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed, Throttled
from rest_framework_simplejwt.tokens import RefreshToken

from .security_models import (
    AssumptionSession, EncryptedTOTPDevice, HashedRecoveryDevice, LoginChallenge,
    PrivilegedAuthState, RecoveryCode, VerifiedAuthSession,
)

log = logging.getLogger(__name__)
BROWSER_BINDING_KEY = "assumption_browser_binding"
DJANGO_SESSION_KEY = "verified_auth_session"
CLAIM_KEYS = ("auth_sid", "auth_epoch", "assume_sid")


def available():
    return bool(getattr(settings, "AUTH_SECURITY_ENABLED", False))


def privileged(user):
    return user.is_staff or user.is_superuser


def enforced(user):
    if not available() or not privileged(user):
        return False
    if getattr(settings, "PRIVILEGED_2FA_ENFORCED", False):
        return True
    return PrivilegedAuthState.objects.filter(user=user, enabled=True).exists()


def fail(code="session_revoked", detail="Authentication must be restarted."):
    return AuthenticationFailed(detail, code=code)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def make_verified(user, state, method):
    return VerifiedAuthSession.objects.create(
        user=user, epoch=state.epoch, method=method,
        expires_at=timezone.now() + timedelta(days=30),
    )


def validate_claims(claims, user):
    """Called at every JWT/service use. Never grant from a positive cache."""
    sid, asid = claims.get("auth_sid"), claims.get("assume_sid")
    if not sid:
        if asid or enforced(user):
            raise fail()
        return None, None
    try:
        session = VerifiedAuthSession.objects.select_related("user").get(pk=sid)
        state = PrivilegedAuthState.objects.get(user=session.user)
        now = timezone.now()
        if (session.revoked_at or session.expires_at <= now or session.epoch != state.epoch
                or claims.get("auth_epoch") != state.epoch or not session.user.is_active
                or not privileged(session.user)):
            raise fail()
        if asid:
            assumption = AssumptionSession.objects.get(pk=asid, actor_session=session, target=user)
            if (assumption.ended_at or assumption.expires_at <= now
                    or not session.user.is_superuser or privileged(user) or not user.is_active):
                raise fail()
            return session, assumption
        if session.user_id != user.pk:
            raise fail()
        return session, None
    except (ValueError, TypeError, DjangoValidationError, PrivilegedAuthState.DoesNotExist,
            VerifiedAuthSession.DoesNotExist, AssumptionSession.DoesNotExist):
        raise fail() from None


def bound_claims(claims):
    return {key: claims[key] for key in CLAIM_KEYS if key in claims}


def token_pair(user, session=None, assumption=None):
    if enforced(user) and not session:
        raise fail("otp_required", "Complete two-factor authentication.")
    refresh = RefreshToken.for_user(user)
    deadline = None
    if session:
        refresh["auth_sid"] = str(session.pk)
        refresh["auth_epoch"] = session.epoch
        deadline = session.expires_at
    if assumption:
        refresh["assume_sid"] = str(assumption.pk)
        deadline = min(deadline, assumption.expires_at)
    if deadline:
        refresh["exp"] = min(refresh["exp"], int(deadline.timestamp()))
    access = refresh.access_token
    access["username"] = user.username
    if deadline:
        access["exp"] = min(access["exp"], int(deadline.timestamp()))
    from groups.services.permissions import PermissionService
    return {
        "success": True, "access": str(access), "access_expires": access["exp"],
        "refresh": str(refresh), "refresh_expires": refresh["exp"],
        "user": {"id": str(user.pk), "username": user.username, "email": user.email},
        "permissions": PermissionService.compute_user_permissions(user),
    }


def challenge_for(user, purpose=None):
    state, _ = PrivilegedAuthState.objects.get_or_create(user=user)
    pending = not EncryptedTOTPDevice.objects.filter(user=user, confirmed=True).exists()
    purpose = purpose or ("enroll" if pending else "login")
    raw = signing.dumps({"nonce": secrets.token_urlsafe(32)}, salt="privileged-login")
    expires = timezone.now() + timedelta(minutes=5)
    LoginChallenge.objects.create(
        digest=digest(raw), user=user, epoch=state.epoch, purpose=purpose, expires_at=expires,
    )
    return {
        "success": False, "otp_required": True, "enrollment_required": purpose in ("enroll", "replace"),
        "challenge": raw, "expires_at": int(expires.timestamp()),
        "methods": ["totp", "recovery"] if not pending else ["totp"],
    }


def _challenge(raw):
    if not isinstance(raw, str) or len(raw) > 1024:
        raise fail("challenge_expired")
    try:
        signing.loads(raw, salt="privileged-login", max_age=300)
        # All paths lock user state before challenge/device to avoid lock inversion.
        row = LoginChallenge.objects.select_related("user").get(digest=digest(raw))
        state = PrivilegedAuthState.objects.select_for_update().get(user=row.user)
        row = LoginChallenge.objects.select_for_update().get(pk=row.pk)
    except (signing.BadSignature, LoginChallenge.DoesNotExist, PrivilegedAuthState.DoesNotExist):
        raise fail("challenge_expired") from None
    if row.consumed_at:
        raise fail("challenge_used")
    if (row.expires_at <= timezone.now() or row.epoch != state.epoch or not row.user.is_active
            or not privileged(row.user)):
        raise fail("challenge_expired")
    if row.attempts >= 5 or (state.locked_until and state.locked_until > timezone.now()):
        raise Throttled(wait=60)
    return row, state


def begin_enrollment(raw):
    with transaction.atomic():
        row, state = _challenge(raw)
        if row.purpose not in ("enroll", "replace"):
            raise fail("wrong_challenge")
        if row.device_id:
            device = row.device
        else:
            device = EncryptedTOTPDevice.objects.create(user=row.user, name="authenticator", confirmed=False)
            row.device = device
            row.save(update_fields=["device"])
        from base64 import b32encode
        return {
            "challenge": raw, "expires_at": int(row.expires_at.timestamp()), "provisioning_uri": device.config_url,
            "manual_key": b32encode(bytes.fromhex(device.seed)).decode().rstrip("="),
        }


def recovery_codes(user):
    HashedRecoveryDevice.objects.filter(user=user).delete()
    device = HashedRecoveryDevice.objects.create(user=user, name="recovery", confirmed=True)
    codes = [secrets.token_hex(12) for _ in range(10)]
    RecoveryCode.objects.bulk_create([RecoveryCode(device=device, digest=make_password(code)) for code in codes])
    return codes


def invalidate_user(user, state=None):
    """Caller holds user-state lock. Epoch makes old access/session tokens unusable."""
    if state is None:
        PrivilegedAuthState.objects.get_or_create(user=user)
        state = PrivilegedAuthState.objects.select_for_update().get(user=user)
    state.epoch += 1
    state.save(update_fields=["epoch"])
    now = timezone.now()
    sessions = VerifiedAuthSession.objects.filter(user=user, revoked_at__isnull=True)
    ids = list(sessions.values_list("pk", flat=True))
    sessions.update(revoked_at=now)
    for assumption in AssumptionSession.objects.select_for_update().filter(
        actor_session_id__in=ids, ended_at__isnull=True,
    ):
        end_assumption(assumption, "security_reset")
    for assumption in AssumptionSession.objects.select_for_update().filter(target=user, ended_at__isnull=True):
        end_assumption(assumption, "target_security_reset")
    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
    for token in OutstandingToken.objects.filter(user=user, expires_at__gt=now):
        BlacklistedToken.objects.get_or_create(token=token)
    LoginChallenge.objects.filter(user=user, consumed_at__isnull=True).update(consumed_at=now)
    return state


def complete_challenge(raw, code, method="totp", *, mint=True):
    error = None
    result = None
    with transaction.atomic():
        row, state = _challenge(raw)
        if method not in ("totp", "recovery") or (row.purpose in ("enroll", "replace") and method != "totp"):
            raise fail("wrong_method")
        row.attempts += 1
        row.save(update_fields=["attempts"])
        if row.purpose in ("enroll", "replace"):
            device = EncryptedTOTPDevice.objects.select_for_update().filter(pk=row.device_id, user=row.user).first()
        elif method == "totp":
            device = EncryptedTOTPDevice.objects.select_for_update().filter(user=row.user, confirmed=True).first()
        elif method == "recovery":
            device = HashedRecoveryDevice.objects.select_for_update().filter(user=row.user, confirmed=True).first()
        else:
            device = None
        if not device or not device.verify_token(code):
            state.failures += 1
            state.locked_until = timezone.now() + timedelta(seconds=min(300, 2 ** min(state.failures, 8)))
            state.save(update_fields=["failures", "locked_until"])
            error = fail("invalid_code", "Invalid verification code.")
        else:
            state.failures = 0
            state.locked_until = None
            state.save(update_fields=["failures", "locked_until"])
            codes = None
            if row.purpose in ("enroll", "replace"):
                EncryptedTOTPDevice.objects.filter(user=row.user).exclude(pk=device.pk).delete()
                device.confirmed = True
                device.save(update_fields=["confirmed"])
                state.enabled = True
                state.save(update_fields=["enabled"])
                invalidate_user(row.user, state)
                codes = recovery_codes(row.user)
            row.consumed_at = timezone.now()
            row.save(update_fields=["consumed_at"])
            session = make_verified(row.user, state, method)
            result = token_pair(row.user, session) if mint else {"session": session, "device": device}
            if codes:
                result["recovery_codes"] = codes
    # Do not raise inside the transaction: failed attempts and throttles must persist.
    if error:
        raise error
    return result


def publish_ended(asid):
    """Best-effort prompt disconnect. Request/delivery checks remain authoritative."""
    try:
        from kombu import Connection, Exchange, Producer
        exchange = Exchange("auth.assumptions", type="fanout", durable=True)
        with Connection(settings.CELERY_BROKER_URL, connect_timeout=1) as connection:
            Producer(connection).publish(
                {"assumption_id": str(asid)}, exchange=exchange, declare=[exchange],
                serializer="json", retry=False,
            )
    except Exception:
        log.warning("Assumption disconnect notification unavailable; durable checks remain enforced")


def end_assumption(assumption, reason):
    if assumption.ended_at:
        return
    assumption.ended_at = timezone.now()
    assumption.end_reason = reason
    assumption.save(update_fields=["ended_at", "end_reason"])
    assumption.audit.ended_at = assumption.ended_at
    assumption.audit.save(update_fields=["ended_at"])
    transaction.on_commit(partial(publish_ended, assumption.pk))


def claims_from_request(request):
    token = getattr(request, "auth", None)
    if token is not None and hasattr(token, "get"):
        return token
    if available() and token is not None and hasattr(token, "token"):
        from .security_models import OAuthCredentialBinding
        binding = OAuthCredentialBinding.objects.select_related("session").filter(
            kind="access", digest=digest(token.token),
        ).first()
        if binding:
            return {"auth_sid": str(binding.session_id), "auth_epoch": binding.session.epoch}
    return {}


def stop_presented_session(request):
    claims = claims_from_request(request)
    if not claims.get("auth_sid"):
        # Logout permits expired/revoked credentials so it cannot use the normal
        # request authenticator, but bearer claims still require a valid signature.
        from rest_framework.authentication import get_authorization_header
        from rest_framework_simplejwt.tokens import AccessToken
        from rest_framework_simplejwt.exceptions import TokenError
        header = get_authorization_header(request).split()
        if len(header) == 2 and header[0].lower() == b"bearer":
            try:
                claims = AccessToken(header[1])
            except TokenError:
                pass
    if not claims.get("auth_sid"):
        # A valid refresh cookie still identifies the session when the access token expired.
        cookie = request.COOKIES.get(getattr(settings, "JWT_COOKIE_NAME", "refresh_token"))
        if cookie:
            try:
                claims = RefreshToken(cookie)
            except Exception:
                return
    if not claims.get("auth_sid"):
        return
    with transaction.atomic():
        # Match refresh/start/exit: actor state -> verified session -> assumption.
        initial = VerifiedAuthSession.objects.filter(pk=claims["auth_sid"]).first()
        if initial is None:
            return
        PrivilegedAuthState.objects.select_for_update().get(user_id=initial.user_id)
        VerifiedAuthSession.objects.select_for_update().get(pk=initial.pk)
        if claims.get("assume_sid"):
            row = AssumptionSession.objects.select_for_update().filter(pk=claims["assume_sid"]).first()
            if row and str(row.actor_session_id) == str(claims["auth_sid"]):
                end_assumption(row, "logout")
        else:
            row = VerifiedAuthSession.objects.select_for_update().filter(pk=claims["auth_sid"]).first()
            if row:
                row.revoked_at = timezone.now()
                row.save(update_fields=["revoked_at"])
                for assumption in AssumptionSession.objects.select_for_update().filter(actor_session=row, ended_at__isnull=True):
                    end_assumption(assumption, "actor_logout")
