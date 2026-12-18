from unittest.mock import Mock, patch

from django.core.exceptions import ValidationError
from django.test import override_settings

from bazaar.test_access import BazaarFixtures


class OnboardingTests(BazaarFixtures):
    def test_profile_accepts_groups_but_not_members(self):
        from bazaar.models import VendorPaymentProfile
        profile = VendorPaymentProfile(sponsor=self.owner, stripe_account_id='acct_test')
        with self.assertRaises(ValidationError):
            profile.full_clean()
        profile.sponsor = self.group
        profile.full_clean()

    @override_settings(FRONTEND_URL='https://app.example.test')
    def test_owner_onboards_standard_account_and_refresh_reuses_it(self):
        from bazaar.models import VendorPaymentProfile
        sdk = Mock()
        sdk.Account.create.return_value = Mock(id='acct_shop')
        sdk.AccountLink.create.return_value = Mock(url='https://stripe.example.test/link')
        with patch('bazaar.payments.stripe_service.StripeService._get_stripe', return_value=sdk):
            self.client.force_authenticate(self.admin)
            path = f'/api/bazaar/payments/connect/{self.group.pk}/onboard'
            self.assertEqual(self.client.post(path).status_code, 403)
            self.client.force_authenticate(self.owner)
            for _ in range(2):
                response = self.client.post(path)
                self.assertEqual(response.status_code, 200, response.content)
            sdk.Account.create.assert_called_once()
            self.assertEqual(sdk.Account.create.call_args.kwargs['type'], 'standard')
            self.assertEqual(VendorPaymentProfile.objects.get().stripe_account_id, 'acct_shop')
            self.assertEqual(sdk.AccountLink.create.call_args.kwargs['return_url'],
                             f'https://app.example.test/groups/{self.group.slug}/counter/payments')

    @override_settings(BAZAAR_SHOPFRONT_DOMAIN='shop.example.test')
    def test_account_update_registers_domain_once_on_the_shop_account(self):
        from bazaar.models import VendorPaymentProfile
        from bazaar.payments.webhooks import handle_account_updated
        profile = VendorPaymentProfile.objects.create(sponsor=self.group, stripe_account_id='acct_shop')
        sdk = Mock()
        with patch('bazaar.payments.stripe_service.StripeService._get_stripe', return_value=sdk):
            for _ in range(2):
                handle_account_updated({'id': 'acct_shop', 'charges_enabled': True,
                                        'payouts_enabled': True, 'details_submitted': True})
        profile.refresh_from_db()
        self.assertTrue(profile.charges_enabled)
        self.assertIsNotNone(profile.apple_pay_domain_registered_at)
        sdk.PaymentMethodDomain.create.assert_called_once()
        self.assertEqual(sdk.PaymentMethodDomain.create.call_args.kwargs['stripe_account'], 'acct_shop')
