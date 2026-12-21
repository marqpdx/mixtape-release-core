from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.test import override_settings
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from rest_framework.test import APIRequestFactory

from bazaar.guest_access import email_hash
from bazaar.models import BazaarOrder
from bazaar.test_access import BazaarFixtures


@override_settings(BAZAAR_EMAIL_HASH_KEY='claim-tests-only')
class GuestClaimTests(BazaarFixtures):
    def setUp(self):
        super().setUp()
        self.buyer.email = ' Claim@Example.test '
        self.buyer.email_verified = False
        self.buyer.save()
        self.guest = BazaarOrder.objects.create(offering=self.offering, amount=2500,
            buyer_name='Guest', buyer_email='claim@example.test', buyer_email_hash=email_hash('claim@example.test'))
        self.other = BazaarOrder.objects.create(offering=self.offering, amount=2500,
            buyer_name='Other', buyer_email='other@example.test', buyer_email_hash=email_hash('other@example.test'))

    def test_only_verified_matching_email_claims_and_repeat_is_harmless(self):
        from accounts.signals import email_verified
        email_verified.send(sender=get_user_model(), user=self.buyer)
        self.guest.refresh_from_db()
        self.assertIsNone(self.guest.buyer_id)
        self.buyer.email_verified = True
        self.buyer.save()
        email_verified.send(sender=get_user_model(), user=self.buyer)
        email_verified.send(sender=get_user_model(), user=self.buyer)
        self.guest.refresh_from_db()
        self.other.refresh_from_db()
        self.assertEqual(self.guest.buyer_id, self.buyer.pk)
        self.assertIsNone(self.other.buyer_id)

    def test_verification_endpoint_emits_claim_signal(self):
        from accounts.api.email_verify_views import EmailVerifyView
        token = default_token_generator.make_token(self.buyer)
        request = APIRequestFactory().post('/api/auth/verify-email', {
            'uid': urlsafe_base64_encode(force_bytes(self.buyer.pk)), 'token': token})
        response = EmailVerifyView.as_view()(request)
        self.assertEqual(response.status_code, 200)
        self.guest.refresh_from_db()
        self.assertEqual(self.guest.buyer_id, self.buyer.pk)

    def test_invitation_verification_emits_claim_signal(self):
        from groups.services.invitations import InvitationService
        self.buyer.is_active = False
        self.buyer.save()
        with patch('groups.services.invitations.send_transactional_email_task'):
            invitation, _ = InvitationService.create_invitation(
                self.group, self.buyer, self.buyer.email, self.owner)
        from groups.models.group import InviteLink
        invite = InviteLink.objects.get(user=self.buyer, group=self.group, is_used=False)
        with patch('groups.services.invitations.MemberStartupService.run'):
            InvitationService.accept_invite_by_shortcode(invite.shortcode, password='test-only-password', username='claimed_buyer')
        self.guest.refresh_from_db()
        self.assertEqual(self.guest.buyer_id, self.buyer.pk)

    @override_settings(BAZAAR_EMAIL_HASH_KEY='')
    def test_unconfigured_hash_key_does_not_claim_or_break_verification(self):
        from accounts.signals import email_verified
        self.buyer.email_verified = True
        self.buyer.save()
        email_verified.send(sender=get_user_model(), user=self.buyer)
        self.guest.refresh_from_db()
        self.assertIsNone(self.guest.buyer_id)
