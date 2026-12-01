"""Authentication lifecycle tests use synthetic users, seeds and real DB state."""
import time
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, override_settings
from django.db import transaction, close_old_connections, connection
from django.utils import timezone
from django_otp.oath import TOTP
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from accounts import security
from accounts.security_models import (
    AssumptionSession, EncryptedTOTPDevice, HashedRecoveryDevice, LoginChallenge,
    PrivilegedAuthState, VerifiedAuthSession,
)
from accounts.security_sessions import PrivilegedAuthenticationForm

User = get_user_model()


@override_settings(AUTH_SECURITY_ENABLED=True, PRIVILEGED_2FA_ENFORCED=True)
class SecurityLifecycleTests(TestCase):
    def setUp(self):
        self.crypto = override_settings(FIELD_ENCRYPTION_KEY=Fernet.generate_key().decode())
        self.crypto.enable()
        self.addCleanup(self.crypto.disable)
        self.actor = User.objects.create_user(username="auth-operator", email="operator@example.test", password="synthetic-password", is_staff=True, is_superuser=True)
        self.member = User.objects.create_user(username="auth-member", email="member@example.test", password="synthetic-password")
        self.client = APIClient()
        self.broker = patch("accounts.security.publish_ended")
        self.broker.start()
        self.addCleanup(self.broker.stop)

    def code(self, device):
        totp = TOTP(bytes.fromhex(device.seed), step=30, digits=6)
        totp.time = time.time()
        return str(totp.token()).zfill(6)

    def enroll(self):
        challenge = security.challenge_for(self.actor)
        security.begin_enrollment(challenge["challenge"])
        device = EncryptedTOTPDevice.objects.get(user=self.actor, confirmed=False)
        payload = security.complete_challenge(challenge["challenge"], self.code(device))
        return payload

    def actor_login(self):
        payload = self.enroll()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + payload["access"])
        self.client.cookies[settings.JWT_COOKIE_NAME] = payload["refresh"]
        return payload

    def test_password_step_sets_no_auth_tokens_or_cookie(self):
        response = self.client.post('/api/auth/token', {"identifier": self.actor.username, "password": "synthetic-password"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["otp_required"])
        self.assertNotIn("access", response.data)
        self.assertNotIn(settings.JWT_COOKIE_NAME, response.cookies)
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_ordinary_member_login_keeps_existing_contract(self):
        response = self.client.post('/api/auth/token', {"identifier": self.member.username, "password": "synthetic-password"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("access", response.data)
        self.assertNotIn("refresh", response.data)
        self.assertTrue(response.cookies[settings.JWT_COOKIE_NAME]["httponly"])

    def test_enrollment_is_confirmed_and_seeds_are_encrypted(self):
        result = self.enroll()
        device = EncryptedTOTPDevice.objects.get(user=self.actor)
        self.assertTrue(device.confirmed)
        self.assertTrue(PrivilegedAuthState.objects.get(user=self.actor).enabled)
        self.assertEqual(len(result["recovery_codes"]), 10)
        from django.db import connection
        with connection.cursor() as cursor:
            cursor.execute('SELECT seed FROM accounts_encryptedtotpdevice WHERE id=%s', [device.pk])
            stored = cursor.fetchone()[0]
        self.assertTrue(stored.startswith("gAAAAA"))
        self.assertNotEqual(stored, device.seed)
        digests = list(HashedRecoveryDevice.objects.get(user=self.actor).codes.values_list('digest', flat=True))
        self.assertFalse(set(digests) & set(result["recovery_codes"]))

    def test_challenge_single_use_and_wrong_purpose(self):
        challenge = security.challenge_for(self.actor)
        security.begin_enrollment(challenge["challenge"])
        device = EncryptedTOTPDevice.objects.get(user=self.actor)
        code = self.code(device)
        security.complete_challenge(challenge["challenge"], code)
        with self.assertRaises(Exception):
            security.complete_challenge(challenge["challenge"], code)
        login = security.challenge_for(self.actor, "login")
        with self.assertRaises(Exception):
            security.begin_enrollment(login["challenge"])

    def test_wrong_attempt_persists_and_replacement_challenge_cannot_evade_account_throttle(self):
        self.enroll()
        challenge = security.challenge_for(self.actor, "login")
        with self.assertRaises(Exception):
            security.complete_challenge(challenge["challenge"], "invalid")
        self.assertEqual(LoginChallenge.objects.get(digest=security.digest(challenge["challenge"])).attempts, 1)
        state = PrivilegedAuthState.objects.get(user=self.actor)
        self.assertEqual(state.failures, 1)
        other = security.challenge_for(self.actor, "login")
        from rest_framework.exceptions import Throttled
        with self.assertRaises(Throttled):
            security.complete_challenge(other["challenge"], "invalid")

    def test_expired_challenge_rejected(self):
        challenge = security.challenge_for(self.actor)
        LoginChallenge.objects.filter(digest=security.digest(challenge["challenge"])).update(expires_at=timezone.now()-timedelta(seconds=1))
        with self.assertRaises(Exception):
            security.begin_enrollment(challenge["challenge"])

    def test_recovery_code_is_single_use(self):
        initial = self.enroll()
        code = initial["recovery_codes"][0]
        challenge = security.challenge_for(self.actor, "login")
        result = security.complete_challenge(challenge["challenge"], code, "recovery")
        self.assertIn("access", result)
        other = security.challenge_for(self.actor, "login")
        with self.assertRaises(Exception):
            security.complete_challenge(other["challenge"], code, "recovery")

    def test_otp_replay_is_rejected_across_challenges(self):
        self.enroll()
        device = EncryptedTOTPDevice.objects.get(user=self.actor)
        challenge = security.challenge_for(self.actor, "login")
        with self.assertRaises(Exception):
            security.complete_challenge(challenge["challenge"], self.code(device))

    def test_old_privileged_access_and_refresh_rejected_after_enrollment(self):
        legacy = RefreshToken.for_user(self.actor)
        old_access = str(legacy.access_token)
        self.enroll()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+old_access)
        self.assertEqual(self.client.get('/api/auth/me').status_code, 401)
        self.client.cookies[settings.JWT_COOKIE_NAME] = str(legacy)
        self.assertEqual(self.client.post('/api/auth/token/refresh', {}).status_code, 401)

    def test_assumption_exit_rejects_copied_access_and_rotated_refresh_without_affecting_member(self):
        self.actor_login()
        independent = security.token_pair(self.member)
        start = self.client.post('/api/auth/assume', {"username": self.member.username})
        self.assertEqual(start.status_code, 200, start.data)
        self.assertNotIn('refresh', start.data)
        assumed_access = start.data['access']
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+assumed_access)
        rotated = self.client.post('/api/auth/token/refresh', {})
        self.assertEqual(rotated.status_code, 200)
        copied_refresh = self.client.cookies[settings.JWT_COOKIE_NAME].value
        exit_response = self.client.post('/api/auth/assume/exit', {})
        self.assertEqual(exit_response.status_code, 200, exit_response.data)
        self.assertIsNotNone(AssumptionSession.objects.get().ended_at)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+assumed_access)
        self.assertEqual(self.client.get('/api/auth/me').status_code, 401)
        self.client.cookies[settings.JWT_COOKIE_NAME] = copied_refresh
        self.assertEqual(self.client.post('/api/auth/token/refresh', {}).status_code, 401)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+independent['access'])
        self.assertEqual(self.client.get('/api/auth/me').status_code, 200)

    def test_expired_assumption_rejected_on_requests(self):
        self.actor_login()
        response = self.client.post('/api/auth/assume', {"username": self.member.username})
        AssumptionSession.objects.update(expires_at=timezone.now()-timedelta(seconds=1))
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+response.data['access'])
        self.assertEqual(self.client.get('/api/auth/me').status_code, 401)
        self.assertEqual(self.client.post('/api/auth/assume/exit', {}).status_code, 401)

    def test_other_browser_cannot_restore_actor(self):
        self.actor_login()
        start = self.client.post('/api/auth/assume', {"username": self.member.username})
        other = APIClient()
        other.credentials(HTTP_AUTHORIZATION='Bearer '+start.data['access'])
        self.assertEqual(other.post('/api/auth/assume/exit', {}).status_code, 403)
        self.assertIsNone(AssumptionSession.objects.get().ended_at)

    def test_logout_revokes_assumption(self):
        self.actor_login()
        start = self.client.post('/api/auth/assume', {"username": self.member.username})
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+start.data['access'])
        self.client.post('/api/auth/logout', {})
        self.assertIsNotNone(AssumptionSession.objects.get().ended_at)
        self.assertEqual(self.client.get('/api/auth/me').status_code, 401)

    def test_recovery_reset_revokes_existing_tokens_and_requires_new_enrollment(self):
        payload = self.actor_login()
        call_command('reset_two_factor', self.actor.username, confirm=True, stdout=StringIO())
        self.assertEqual(self.client.get('/api/auth/me').status_code, 401)
        response = self.client.post('/api/auth/token', {"identifier": self.actor.username, "password": "synthetic-password"})
        self.assertTrue(response.data['enrollment_required'])
        self.assertNotIn('access', response.data)

    def test_admin_password_alone_is_rejected(self):
        self.enroll()
        form = PrivilegedAuthenticationForm(data={"username": self.actor.username, "password": "synthetic-password"})
        self.assertFalse(form.is_valid())

    def test_seed_plaintext_bypass_is_rejected(self):
        from accounts.fields import EncryptedOTPSeedField
        from fundamentals.encrypted_fields import EncryptedFieldDecryptError
        field = EncryptedOTPSeedField()
        for value in ('plain', 'e2e:opaque'):
            with self.assertRaises(EncryptedFieldDecryptError):
                field.from_db_value(value, None, None)

    @override_settings(AUTH_SECURITY_ENABLED=False)
    def test_disabled_rollout_preserves_password_login(self):
        response = self.client.post('/api/auth/token', {"identifier": self.actor.username, "password": "synthetic-password"})
        self.assertEqual(response.status_code, 200)
        self.assertIn('access', response.data)


    def test_bearer_only_logout_revokes_verified_family(self):
        payload = self.actor_login()
        self.client.cookies.clear()
        self.assertEqual(self.client.post('/api/auth/logout', {}).status_code, 200)
        self.assertIsNotNone(VerifiedAuthSession.objects.get().revoked_at)
        other = APIClient()
        other.cookies[settings.JWT_COOKIE_NAME] = payload['refresh']
        self.assertEqual(other.post('/api/auth/token/refresh', {}).status_code, 401)

    def test_bearer_only_logout_revokes_assumption_not_member_or_actor(self):
        self.actor_login()
        start = self.client.post('/api/auth/assume', {"username": self.member.username})
        other = APIClient()
        other.credentials(HTTP_AUTHORIZATION='Bearer '+start.data['access'])
        self.assertEqual(other.post('/api/auth/logout', {}).status_code, 200)
        self.assertIsNotNone(AssumptionSession.objects.get().ended_at)
        self.assertIsNone(VerifiedAuthSession.objects.get().revoked_at)

    def test_invalid_bearer_cannot_revoke_session_by_injected_claims(self):
        self.actor_login()
        import base64, json
        claims = {"auth_sid": str(VerifiedAuthSession.objects.get().pk)}
        forged = 'eyJhbGciOiJub25lIn0.'+base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip('=')+'.'
        other = APIClient()
        other.credentials(HTTP_AUTHORIZATION='Bearer '+forged)
        self.assertEqual(other.post('/api/auth/logout', {}).status_code, 200)
        self.assertIsNone(VerifiedAuthSession.objects.get().revoked_at)

    def test_actor_logout_revokes_dependent_assumption(self):
        payload = self.actor_login()
        self.client.post('/api/auth/assume', {"username": self.member.username})
        other = APIClient()
        other.credentials(HTTP_AUTHORIZATION='Bearer '+payload['access'])
        other.post('/api/auth/logout', {})
        self.assertIsNotNone(AssumptionSession.objects.get().ended_at)

    def test_assumption_csrf_missing_and_wrong_origin_denied(self):
        payload = self.enroll()
        strict = APIClient(enforce_csrf_checks=True)
        strict.credentials(HTTP_AUTHORIZATION='Bearer '+payload['access'])
        self.assertEqual(strict.post('/api/auth/assume', {"username": self.member.username}).status_code, 403)
        csrf = strict.get('/api/csrf/').json()['csrfToken']
        self.assertEqual(strict.post('/api/auth/assume', {"username": self.member.username},
            HTTP_X_CSRFTOKEN=csrf, HTTP_ORIGIN='https://untrusted.example.test').status_code, 403)
        start = strict.post('/api/auth/assume', {"username": self.member.username}, HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(start.status_code, 200, start.data)
        strict.credentials(HTTP_AUTHORIZATION='Bearer '+start.data['access'])
        self.assertEqual(strict.post('/api/auth/assume/exit', {}).status_code, 403)
        self.assertEqual(strict.post('/api/auth/assume/exit', {}, HTTP_X_CSRFTOKEN=csrf).status_code, 200)

    def test_nested_privileged_target_and_stale_stepup_denied(self):
        self.actor_login()
        staff = User.objects.create_user(username='other-staff', is_staff=True)
        self.assertEqual(self.client.post('/api/auth/assume', {"username": staff.username}).status_code, 400)
        VerifiedAuthSession.objects.update(verified_at=timezone.now()-timedelta(minutes=11))
        self.assertEqual(self.client.post('/api/auth/assume', {"username": self.member.username}).status_code, 403)
        VerifiedAuthSession.objects.update(verified_at=timezone.now())
        start = self.client.post('/api/auth/assume', {"username": self.member.username})
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+start.data['access'])
        self.assertEqual(self.client.post('/api/auth/assume', {"username": self.member.username}).status_code, 403)

    def test_promotion_and_actor_demotion_revoke_assumption(self):
        self.actor_login()
        start = self.client.post('/api/auth/assume', {"username": self.member.username})
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+start.data['access'])
        User.objects.filter(pk=self.member.pk).update(is_staff=True)
        self.assertEqual(self.client.get('/api/auth/me').status_code, 401)
        User.objects.filter(pk=self.member.pk).update(is_staff=False)
        User.objects.filter(pk=self.actor.pk).update(is_superuser=False)
        self.assertEqual(self.client.get('/api/auth/me').status_code, 401)

    def test_recovery_regeneration_revokes_old_credentials_and_codes(self):
        old = self.actor_login()
        response = self.client.post('/api/auth/two-factor/recovery/regenerate', {"password": 'synthetic-password'})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data['recovery_codes']), 10)
        self.assertEqual(self.client.get('/api/auth/me').status_code, 401)
        challenge = security.challenge_for(self.actor)
        from rest_framework.exceptions import AuthenticationFailed
        with self.assertRaises(AuthenticationFailed):
            security.complete_challenge(challenge['challenge'], old['recovery_codes'][0], 'recovery')

    def test_replacement_requires_current_factor_and_invalidates_prior_device(self):
        self.actor_login()
        old_id = EncryptedTOTPDevice.objects.get().pk
        response = self.client.post('/api/auth/two-factor/replace/begin', {"password": 'wrong'})
        self.assertEqual(response.status_code, 403)
        response = self.client.post('/api/auth/two-factor/replace/begin', {"password": 'synthetic-password'})
        self.assertEqual(response.status_code, 200, response.data)
        new_device = EncryptedTOTPDevice.objects.get(confirmed=False)
        done = self.client.post('/api/auth/two-factor/replace/confirm', {
            'challenge': response.data['challenge'], 'code': self.code(new_device)})
        self.assertEqual(done.status_code, 200, done.data)
        self.assertFalse(EncryptedTOTPDevice.objects.filter(pk=old_id).exists())
        self.assertEqual(self.client.get('/api/auth/me').status_code, 401)

    def test_password_only_cannot_replace_enabled_factor(self):
        self.enroll()
        other = APIClient()
        response = other.post('/api/auth/two-factor/enroll/begin', {
            'identifier': self.actor.username, 'password': 'synthetic-password'})
        self.assertEqual(response.status_code, 403)

    def test_admin_preserves_staff_restriction_and_accepts_verified_staff(self):
        from accounts.security_sessions import PrivilegedAdminAuthenticationForm
        self.enroll()
        result = self.client.post('/admin/login/?next=/admin/', {
            'username': self.member.username, 'password': 'synthetic-password'})
        self.assertNotIn('_auth_user_id', self.client.session)
        # Use a recovery code so this does not replay the enrollment TOTP.
        code = security.recovery_codes(self.actor)[0]
        result = self.client.post('/admin/login/?next=/admin/', {
            'username': self.actor.username, 'password': 'synthetic-password',
            'verification_code': code, 'verification_method': 'recovery', 'next': '/admin/'})
        self.assertEqual(result.status_code, 302)
        self.assertIn(security.DJANGO_SESSION_KEY, self.client.session)
        self.assertEqual(self.client.get('/admin/').status_code, 200)
        with transaction.atomic():
            security.invalidate_user(self.actor)
        self.assertEqual(self.client.get('/admin/').status_code, 302)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_password_session_cannot_bypass_browsable_or_admin_gate(self):
        self.enroll()
        self.client.force_login(self.actor)
        self.assertEqual(self.client.get('/admin/').status_code, 302)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_explicit_jwt_consumers_reject_revoked_access(self):
        payload = self.actor_login()
        self.client.cookies.clear()
        self.client.post('/api/auth/logout', {})
        from rest_framework.test import APIRequestFactory
        from accounts.api.authentication import DenylistJWTAuthentication
        from dispatch.api.views import DispatchContentYjsStateView
        self.assertIn(DenylistJWTAuthentication, DispatchContentYjsStateView.authentication_classes)
        # Authentication itself must reject even on views overriding the defaults.
        request = APIRequestFactory().get('/', HTTP_AUTHORIZATION='Bearer '+payload['access'])
        from rest_framework.exceptions import APIException
        with self.assertRaises(APIException):
            DenylistJWTAuthentication().authenticate(request)

    def test_assumed_user_cannot_mint_mcp_runtime_token(self):
        self.actor_login()
        start = self.client.post('/api/auth/assume', {'username': self.member.username})
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+start.data['access'])
        response = self.client.post('/api/me/mcp-tokens/', {})
        self.assertEqual(response.status_code, 403, response.data)

    def test_oauth_code_refresh_and_access_bind_to_verified_session(self):
        from oauth2_provider.models import get_application_model
        from oauthlib.common import Request
        from accounts.security_oauth import VerifiedOAuth2Validator, current_verified_session
        self.enroll()
        app = get_application_model().objects.create(
            user=self.actor, name='synthetic-app', client_type='confidential',
            authorization_grant_type='authorization-code', redirect_uris='https://client.example.test/callback')
        validator = VerifiedOAuth2Validator()
        request = Request('https://core.example.test/oauth/authorize', http_method='POST')
        request.user = self.actor
        request.client = app
        request.scopes = ['read']
        request.redirect_uri = 'https://client.example.test/callback'
        session = VerifiedAuthSession.objects.get()
        marker = current_verified_session.set(str(session.pk))
        try:
            validator.save_authorization_code(app.client_id, {'code': 'synthetic-authorization-code'}, request)
        finally:
            current_verified_session.reset(marker)
        exchange = Request('https://core.example.test/oauth/token', http_method='POST')
        exchange.client = app
        exchange.grant_type = 'authorization_code'
        self.assertTrue(validator.validate_code(app.client_id, 'synthetic-authorization-code', app, exchange))
        token = {'access_token': 'synthetic-oauth-access', 'refresh_token': 'synthetic-oauth-refresh',
                 'expires_in': 3600, 'token_type': 'Bearer', 'scope': 'read'}
        validator.save_bearer_token(token, exchange)
        resource = Request('https://core.example.test/resource')
        self.assertTrue(validator.validate_bearer_token(token['access_token'], ['read'], resource))
        refresh = Request('https://core.example.test/oauth/token', http_method='POST')
        self.assertTrue(validator.validate_refresh_token(token['refresh_token'], app, refresh))
        User.objects.filter(pk=self.actor.pk).update(is_staff=False, is_superuser=False)
        self.assertFalse(validator.validate_bearer_token(token['access_token'], ['read'], resource))
        self.assertFalse(validator.validate_refresh_token(token['refresh_token'], app, refresh))
        User.objects.filter(pk=self.actor.pk).update(is_staff=True, is_superuser=True)
        session.revoked_at = timezone.now()
        session.save()
        self.assertFalse(validator.validate_code(app.client_id, 'synthetic-authorization-code', app, exchange))
        self.assertFalse(validator.validate_refresh_token(token['refresh_token'], app, refresh))
        self.assertFalse(validator.validate_bearer_token(token['access_token'], ['read'], resource))

    def test_legacy_oauth_and_password_grant_cannot_bypass_factor(self):
        from oauth2_provider.models import get_application_model, get_access_token_model
        from oauthlib.common import Request
        from accounts.security_oauth import VerifiedOAuth2Validator
        self.enroll()
        app = get_application_model().objects.create(user=self.actor, name='synthetic-app',
            client_type='confidential', authorization_grant_type='password')
        validator = VerifiedOAuth2Validator()
        request = Request('https://core.example.test/oauth/token', http_method='POST', body='username=synthetic')
        self.assertFalse(validator.validate_user(self.actor.username, 'synthetic-password', app, request))
        get_access_token_model().objects.create(user=self.actor, application=app, token='synthetic-unbound',
            expires=timezone.now()+timedelta(hours=1), scope='read')
        self.assertFalse(validator.validate_bearer_token('synthetic-unbound', ['read'], request))

    def test_assumption_cannot_establish_independent_credentials(self):
        self.actor_login()
        start = self.client.post('/api/auth/assume', {'username': self.member.username})
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+start.data['access'])
        for path in ('/api/me/mcp-tokens/', '/api/me/ai-accounts/claude/connect/',
                     '/api/me/ai-accounts/claude/login/code/', '/api/push/register/'):
            response = self.client.post(path, {})
            self.assertEqual(response.status_code, 403, (path, response.data))
        self.assertEqual(self.client.get('/oauth/applications/').status_code, 403)
        self.assertEqual(self.client.get('/admin/').status_code, 403)

    def test_service_tokens_bind_membership_and_reject_legacy_versions(self):
        import jwt
        from chat.models import Conversation, ConversationParticipant
        self.actor_login()
        start = self.client.post('/api/auth/assume', {'username': self.member.username})
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+start.data['access'])
        conversation = Conversation.objects.create(title='synthetic-private', created_by=self.member)
        ConversationParticipant.objects.create(conversation=conversation, user=self.member)
        ws = self.client.post('/api/livewire/token', {}).data['token']
        exchange = APIClient()
        response = exchange.post('/api/livewire/exchange', {'ws_token': ws, 'conv': conversation.slug})
        self.assertEqual(response.status_code, 200, response.data)
        service = response.data['service_token']
        exchange.credentials(HTTP_AUTHORIZATION='Bearer '+service)
        self.assertEqual(exchange.post('/api/livewire/room', {'room': 'conv:'+conversation.slug}).status_code, 200)
        ConversationParticipant.objects.filter(conversation=conversation, user=self.member).delete()
        self.assertEqual(exchange.post('/api/livewire/room', {'room': 'conv:'+conversation.slug}).status_code, 403)
        from livewire.auth import _decode_service_jwt, InternalServiceAuthentication
        claims = _decode_service_jwt(service)
        claims.pop('security_v')
        legacy = jwt.encode(claims, settings.SERVICE_JWT_SECRET, algorithm=settings.SERVICE_JWT_ALG)
        exchange.credentials(HTTP_AUTHORIZATION='Bearer '+legacy)
        self.assertIn(exchange.get('/api/livewire/session').status_code, (401, 403))
        # Even the generic internal-service validator must reject a revoked binding.
        from rest_framework.test import APIRequestFactory
        from rest_framework.exceptions import APIException
        self.client.post('/api/auth/assume/exit', {})
        request = APIRequestFactory().get('/', HTTP_AUTHORIZATION='Bearer '+service)
        with self.assertRaises(APIException):
            InternalServiceAuthentication().authenticate(request)

    def test_privilege_restoration_cannot_revive_old_authority(self):
        self.actor_login()
        start = self.client.post('/api/auth/assume', {'username': self.member.username})
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+start.data['access'])
        self.member.is_staff = True
        self.member.save(update_fields=['is_staff'])
        self.member.is_staff = False
        self.member.save(update_fields=['is_staff'])
        self.assertIsNotNone(AssumptionSession.objects.get().ended_at)
        self.assertEqual(self.client.get('/api/auth/me').status_code, 401)
        self.actor.is_superuser = False
        self.actor.save(update_fields=['is_superuser'])
        self.actor.is_superuser = True
        self.actor.save(update_fields=['is_superuser'])
        self.assertIsNotNone(VerifiedAuthSession.objects.get().revoked_at)

    def test_websocket_and_cached_service_tokens_stop_on_exit(self):
        from livewire.api.views import _verify_ws_token
        from livewire.auth import _decode_service_jwt
        self.actor_login()
        start = self.client.post('/api/auth/assume', {'username': self.member.username})
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+start.data['access'])
        ws = self.client.post('/api/livewire/token', {})
        self.assertEqual(ws.status_code, 200, ws.data)
        ws_claims = _verify_ws_token(ws.data['token'])
        self.assertIn('assume_sid', ws_claims)
        exchange = APIClient()
        svc = exchange.post('/api/livewire/exchange', {'ws_token': ws.data['token']})
        self.assertEqual(svc.status_code, 200, svc.data)
        service_claims = _decode_service_jwt(svc.data['service_token'])
        self.assertEqual(service_claims['assume_sid'], ws_claims['assume_sid'])
        self.assertLessEqual(service_claims['exp'], ws_claims['exp'])
        exchange.credentials(HTTP_AUTHORIZATION='Bearer '+svc.data['service_token'])
        self.assertEqual(exchange.get('/api/livewire/session').status_code, 200)
        self.assertEqual(exchange.post('/api/livewire/room', {'room': 'conv:not-a-participant'}).status_code, 403)
        self.assertEqual(self.client.post('/api/auth/assume/exit', {}).status_code, 200)
        self.assertIn(exchange.get('/api/livewire/session').status_code, (401, 403))
        exchange.credentials()
        self.assertEqual(exchange.post('/api/livewire/exchange', {'ws_token': ws.data['token']}).status_code, 401)


@override_settings(AUTH_SECURITY_ENABLED=True, PRIVILEGED_2FA_ENFORCED=True)
class SecurityConcurrencyTests(TransactionTestCase):
    setUp = SecurityLifecycleTests.setUp
    code = SecurityLifecycleTests.code
    enroll = SecurityLifecycleTests.enroll
    actor_login = SecurityLifecycleTests.actor_login

    def test_concurrent_single_use_verification(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from rest_framework.exceptions import APIException
        self.assertEqual(connection.vendor, 'postgresql', 'Concurrency acceptance requires PostgreSQL')
        first = self.enroll()
        raw = security.challenge_for(self.actor)['challenge']
        barrier = Barrier(2)
        def verify():
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                try:
                    security.complete_challenge(raw, first['recovery_codes'][0], 'recovery')
                    return 'ok'
                except APIException:
                    return 'rejected'
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: verify(), range(2)))
        self.assertCountEqual(results, ['ok', 'rejected'])
        self.assertEqual(VerifiedAuthSession.objects.count(), 2)

    def test_refresh_blocked_by_exit_observes_revocation(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        self.actor_login()
        start = self.client.post('/api/auth/assume', {'username': self.member.username})
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+start.data['access'])
        raw = self.client.cookies[settings.JWT_COOKIE_NAME].value
        entered = Event()
        def refresh():
            close_old_connections()
            try:
                client = APIClient()
                client.cookies[settings.JWT_COOKIE_NAME] = raw
                entered.set()
                return client.post('/api/auth/token/refresh', {}).status_code
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                PrivilegedAuthState.objects.select_for_update().get(user=self.actor)
                pending = pool.submit(refresh)
                self.assertTrue(entered.wait(5))
                response = self.client.post('/api/auth/assume/exit', {})
                self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(pending.result(timeout=10), 401)
