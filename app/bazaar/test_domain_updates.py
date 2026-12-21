from unittest.mock import Mock, patch

import stripe
from django.test import override_settings

from bazaar.models import StripeEvent, VendorPaymentProfile
from bazaar.test_access import BazaarFixtures


class DomainUpdateTests(BazaarFixtures):
    def setUp(self):
        super().setUp()
        self.profile = VendorPaymentProfile.objects.create(sponsor=self.group, stripe_account_id='acct_domain')

    def event(self, event_id):
        return {'id': event_id, 'type': 'account.updated', 'account': 'acct_domain', 'livemode': False,
                'data': {'object': {'id': 'acct_domain', 'charges_enabled': True,
                                    'payouts_enabled': True, 'details_submitted': True}}}

    def deliver(self, event):
        with patch('bazaar.payments.webhooks.stripe.Webhook.construct_event', return_value=event):
            return self.client.post('/api/bazaar/payments/webhook/connect', data='{}', content_type='application/json')

    @override_settings(BAZAAR_SHOPFRONT_DOMAIN='shop.example.test')
    def test_failure_keeps_flags_and_next_update_retries_domain(self):
        sdk = Mock()
        sdk.PaymentMethodDomain.create.side_effect = stripe.APIConnectionError('Temporary failure')
        with patch('bazaar.payments.stripe_service.StripeService._get_stripe', return_value=sdk):
            response = self.deliver(self.event('evt_domain_failure'))
            self.assertEqual(response.status_code, 200, response.content)
            self.profile.refresh_from_db()
            self.assertTrue(self.profile.charges_enabled)
            self.assertTrue(self.profile.payouts_enabled)
            self.assertTrue(self.profile.details_submitted)
            self.assertIsNone(self.profile.apple_pay_domain_registered_at)
            self.assertIn('domain_registration_failed', StripeEvent.objects.get(event_id='evt_domain_failure').error)
            sdk.PaymentMethodDomain.create.side_effect = None
            self.assertEqual(self.deliver(self.event('evt_domain_retry')).status_code, 200)
        self.profile.refresh_from_db()
        self.assertIsNotNone(self.profile.apple_pay_domain_registered_at)
        self.assertEqual(sdk.PaymentMethodDomain.create.call_count, 2)
        self.assertEqual(StripeEvent.objects.get(event_id='evt_domain_retry').error, '')

    @override_settings(BAZAAR_SHOPFRONT_DOMAIN='')
    def test_missing_domain_configuration_also_keeps_flags(self):
        self.assertEqual(self.deliver(self.event('evt_domain_unconfigured')).status_code, 200)
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.charges_enabled)
        self.assertIsNone(self.profile.apple_pay_domain_registered_at)
        self.assertIn('shopfront_domain_not_configured', StripeEvent.objects.get().error)

    @override_settings(STRIPE_CONNECT_WEBHOOK_SECRET='')
    def test_unset_connect_secret_message_names_the_connect_setting(self):
        response = self.client.post('/api/bazaar/payments/webhook/connect', data='{}', content_type='application/json')
        self.assertEqual(response.status_code, 500)
        self.assertIn('STRIPE_CONNECT_WEBHOOK_SECRET', response.content.decode())

    def test_missing_account_has_its_own_error_code(self):
        event = self.event('evt_no_account')
        event.pop('account')
        self.assertEqual(self.deliver(event).status_code, 200)
        self.assertIn('missing_account', StripeEvent.objects.get().error)
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.charges_enabled)
