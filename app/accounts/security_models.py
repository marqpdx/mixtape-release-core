"""Durable privileged authentication and bounded assumption state."""
import secrets
import time
import uuid
from base64 import b32encode
from urllib.parse import quote, urlencode

from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.db import models
from django.utils import timezone
from django_otp.models import Device, ThrottlingMixin
from django_otp.oath import TOTP

from .fields import EncryptedOTPSeedField


def new_seed():
    return secrets.token_hex(20)


class PrivilegedAuthState(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    epoch = models.PositiveIntegerField(default=0)
    enabled = models.BooleanField(default=False)
    failures = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)


class EncryptedTOTPDevice(ThrottlingMixin, Device):
    seed = EncryptedOTPSeedField(default=new_seed)
    last_t = models.BigIntegerField(default=-1)

    def get_throttle_factor(self):
        return 1

    @property
    def config_url(self):
        key = b32encode(bytes.fromhex(self.seed)).decode().rstrip("=")
        return "otpauth://totp/" + quote("Crossroads:" + self.user.get_username(), safe="") + "?" + urlencode({
            "secret": key, "issuer": "Crossroads", "digits": 6, "period": 30,
        })

    def verify_token(self, token):
        allowed, _ = self.verify_is_allowed()
        if not allowed:
            return False
        valid = isinstance(token, str) and len(token) == 6 and token.isascii() and token.isdigit()
        if valid:
            totp = TOTP(bytes.fromhex(self.seed), step=30, digits=6)
            totp.time = time.time()
            valid = totp.verify(int(token), tolerance=1, min_t=self.last_t + 1)
        if valid:
            self.last_t = totp.t()
            self.throttle_reset(commit=False)
            self.save()
        else:
            self.throttle_increment()
        return bool(valid)


class HashedRecoveryDevice(ThrottlingMixin, Device):
    def get_throttle_factor(self):
        return 1

    def verify_token(self, token):
        allowed, _ = self.verify_is_allowed()
        if not allowed or not isinstance(token, str) or len(token) > 128:
            return False
        # Caller holds the device row lock. Never query a plaintext code column.
        for item in self.codes.select_for_update().all():
            if check_password(token, item.digest):
                item.delete()
                self.throttle_reset()
                return True
        self.throttle_increment()
        return False


class RecoveryCode(models.Model):
    device = models.ForeignKey(HashedRecoveryDevice, on_delete=models.CASCADE, related_name="codes")
    digest = models.CharField(max_length=256)


class VerifiedAuthSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    epoch = models.PositiveIntegerField()
    verified_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    method = models.CharField(max_length=16)


class LoginChallenge(models.Model):
    digest = models.CharField(primary_key=True, max_length=64)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    epoch = models.PositiveIntegerField()
    purpose = models.CharField(max_length=16, default="login")
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    consumed_at = models.DateTimeField(null=True, blank=True)
    device = models.ForeignKey(EncryptedTOTPDevice, null=True, on_delete=models.CASCADE)


class AssumptionSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor_session = models.ForeignKey(VerifiedAuthSession, on_delete=models.CASCADE)
    target = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    started_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=32, blank=True)
    browser_binding = models.CharField(max_length=64)
    audit = models.OneToOneField("accounts.ImpersonationAuditLog", on_delete=models.PROTECT)


class OAuthCredentialBinding(models.Model):
    kind = models.CharField(max_length=8)
    digest = models.CharField(max_length=64)
    session = models.ForeignKey(VerifiedAuthSession, on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["kind", "digest"], name="unique_oauth_security_binding")]
