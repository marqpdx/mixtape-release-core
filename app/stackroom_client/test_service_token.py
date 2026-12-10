import jwt
from django.test import SimpleTestCase, override_settings

from stackroom_client import StackroomClientError, mint_service_token, service_headers

SECRET = "test-stackroom-service-secret-at-least-32-bytes"
MASTER = "test-master-service-secret-at-least-32-bytes-x"


@override_settings(
    STACKROOM_SERVICE_JWT_SECRET=SECRET,
    STACKROOM_SERVICE_JWT_KID="core",
    SERVICE_JWT_SECRET=MASTER,
    SERVICE_JWT_TTL_SECONDS=600,
)
class MintStackroomServiceTokenTests(SimpleTestCase):
    """The Stackroom key split (handoff-2026-12-10-opie-stackroom-key-split.md):
    every core -> Stackroom call signs with STACKROOM_SERVICE_JWT_SECRET under
    kid `core`, never with SERVICE_JWT_SECRET, and fails closed."""

    def decode(self, token, secret=SECRET):
        return jwt.decode(token, secret, algorithms=["HS256"], issuer="mixtape", audience="django-ir")

    def test_signed_with_stackroom_secret_under_kid(self):
        token = mint_service_token()
        self.assertEqual(jwt.get_unverified_header(token)["kid"], "core")
        claims = self.decode(token)
        self.assertEqual(claims["sub"], "django")
        self.assertTrue(claims["iat"] <= claims["nbf"] < claims["exp"])

    def test_subject_override_is_honored(self):
        self.assertEqual(self.decode(mint_service_token("switchboard"))["sub"], "switchboard")

    def test_not_verifiable_with_the_master_secret(self):
        with self.assertRaises(jwt.PyJWTError):
            self.decode(mint_service_token(), MASTER)

    def test_service_headers_use_the_same_minter(self):
        self.decode(service_headers()["X-Service-Token"])

    @override_settings(SERVICE_JWT_TTL_SECONDS=3600)
    def test_lifetime_capped_at_stackrooms_limit(self):
        claims = self.decode(mint_service_token())
        self.assertLessEqual(claims["exp"] - claims["iat"], 600)

    @override_settings(STACKROOM_SERVICE_JWT_SECRET=None)
    def test_unset_secret_fails_closed_without_falling_back(self):
        with self.assertRaises(StackroomClientError):
            mint_service_token()

    @override_settings(STACKROOM_SERVICE_JWT_KID="unset-deployment")
    def test_placeholder_kid_refused(self):
        with self.assertRaises(StackroomClientError):
            mint_service_token()

    @override_settings(STACKROOM_SERVICE_JWT_KID="")
    def test_empty_kid_refused(self):
        with self.assertRaises(StackroomClientError):
            mint_service_token()
