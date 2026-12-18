from unittest.mock import Mock, patch
from django.test import override_settings
from bazaar.test_access import BazaarFixtures
from bazaar.models import VendorPaymentProfile


class DirectChargeTests(BazaarFixtures):
    @override_settings(STRIPE_PUBLISHABLE_KEY='pk_test_mock_only', BAZAAR_PLATFORM_FEE_PERCENT=0)
    def test_client_account_is_ignored_and_no_platform_transfer_or_fee(self):
        VendorPaymentProfile.objects.create(sponsor=self.group, stripe_account_id='acct_shop', charges_enabled=True)
        sdk = Mock()
        sdk.PaymentIntent.create.return_value = Mock(id='pi_shop', client_secret='mock_secret')
        self.client.force_authenticate(self.buyer)
        with patch('bazaar.payments.stripe_service.StripeService._get_stripe', return_value=sdk):
            response = self.client.post('/api/bazaar/payments/create-intent',
                {'order_id': str(self.order.pk), 'connected_account_id': 'acct_attacker', 'stripe_account': 'acct_attacker'})
        self.assertEqual(response.status_code, 200, response.content)
        params = sdk.PaymentIntent.create.call_args.kwargs
        self.assertEqual(params['stripe_account'], 'acct_shop')
        self.assertEqual(params['automatic_payment_methods'], {'enabled': True})
        self.assertNotIn('transfer_data', params)
        self.assertNotIn('application_fee_amount', params)
        self.assertEqual(response.data['stripe_account'], 'acct_shop')
        self.assertEqual(response.data['publishable_key'], 'pk_test_mock_only')

    def test_missing_or_disabled_profile_refuses_before_stripe(self):
        from bazaar.payments.stripe_service import StripeService, StripeServiceError
        with patch.object(StripeService, '_get_stripe') as sdk:
            with self.assertRaises(StripeServiceError):
                StripeService.create_payment_intent(self.order)
            VendorPaymentProfile.objects.create(sponsor=self.group, stripe_account_id='acct_shop')
            with self.assertRaises(StripeServiceError):
                StripeService.create_payment_intent(self.order)
            sdk.assert_not_called()
