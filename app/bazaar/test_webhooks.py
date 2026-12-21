from unittest.mock import patch
from django.test import override_settings
from bazaar.test_access import BazaarFixtures
from bazaar.models import VendorPaymentProfile


class WebhookTests(BazaarFixtures):
    def setUp(self):
        super().setUp()
        VendorPaymentProfile.objects.create(sponsor=self.group, stripe_account_id='acct_shop', charges_enabled=True)
        self.order.stripe_payment_intent_id = 'pi_shop'
        self.order.save()

    def event(self, account='acct_shop', event_type='payment_intent.succeeded'):
        return {'id': 'evt_test', 'type': event_type, 'account': account, 'livemode': False,
                'data': {'object': {'id': 'pi_shop', 'latest_charge': 'ch_shop',
                                    'last_payment_error': {'message': 'Card declined'}}}}

    def deliver(self, event, path='/api/bazaar/payments/webhook/connect'):
        with patch('bazaar.payments.webhooks.stripe.Webhook.construct_event', return_value=event):
            return self.client.post(path, data='{}', content_type='application/json', HTTP_STRIPE_SIGNATURE='mock')

    def test_duplicate_event_confirms_once(self):
        from bazaar.models import StripeEvent
        from bazaar.payments.stripe_service import StripeService
        with patch.object(StripeService, 'handle_payment_success', wraps=StripeService.handle_payment_success) as confirm:
            self.assertEqual(self.deliver(self.event()).status_code, 200)
            self.assertEqual(self.deliver(self.event()).status_code, 200)
            confirm.assert_called_once()
        self.order.refresh_from_db()
        self.assertNotEqual(self.order.status, 'pending')
        self.assertIsNotNone(StripeEvent.objects.get().processed_at)

    def test_wrong_merchant_never_confirms(self):
        from bazaar.models import StripeEvent
        with self.assertLogs('bazaar.payments.webhooks', level='ERROR'):
            self.assertEqual(self.deliver(self.event(account='acct_wrong')).status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'pending')
        self.assertIn('merchant', StripeEvent.objects.get().error)

    def test_payment_failure_records_note_without_confirming(self):
        self.assertEqual(self.deliver(self.event(event_type='payment_intent.payment_failed')).status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'cancelled')
        self.assertIn('Card declined', self.order.vendor_note)

    @override_settings(STRIPE_CONNECT_WEBHOOK_SECRET='')
    def test_connect_secret_missing_fails_closed(self):
        with patch('bazaar.payments.webhooks.stripe.Webhook.construct_event') as verify:
            response = self.client.post('/api/bazaar/payments/webhook/connect', data='{}', content_type='application/json')
        self.assertEqual(response.status_code, 500)
        verify.assert_not_called()

    @override_settings(STRIPE_WEBHOOK_SECRET='platform_mock', STRIPE_CONNECT_WEBHOOK_SECRET='connect_mock')
    def test_endpoints_use_different_secrets(self):
        for suffix, secret in (('', 'platform_mock'), ('/connect', 'connect_mock')):
            event = self.event(event_type='unhandled.test')
            event['id'] += suffix
            with patch('bazaar.payments.webhooks.stripe.Webhook.construct_event', return_value=event) as verify:
                response = self.client.post('/api/bazaar/payments/webhook' + suffix, data='{}', content_type='application/json')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(verify.call_args.args[2], secret)

    def test_dispute_records_vendor_note(self):
        event = self.event(event_type='charge.dispute.created')
        event['data']['object'] = {'id': 'dp_test', 'payment_intent': 'pi_shop', 'reason': 'fraudulent'}
        self.assertEqual(self.deliver(event).status_code, 200)
        self.order.refresh_from_db()
        self.assertIn('dp_test', self.order.vendor_note)

    def test_unexpected_failure_rolls_back_event_and_can_retry(self):
        from bazaar.models import StripeEvent
        with patch('bazaar.payments.webhooks.StripeService.handle_payment_success', side_effect=RuntimeError('temporary')):
            self.assertEqual(self.deliver(self.event()).status_code, 500)
        self.assertFalse(StripeEvent.objects.exists())
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'pending')
        self.assertEqual(self.deliver(self.event()).status_code, 200)
        self.assertIsNotNone(StripeEvent.objects.get().processed_at)

    def test_invalid_signature_does_not_record_event(self):
        import stripe
        from bazaar.models import StripeEvent
        with patch('bazaar.payments.webhooks.stripe.Webhook.construct_event',
                   side_effect=stripe.SignatureVerificationError('invalid', 'mock')):
            response = self.client.post('/api/bazaar/payments/webhook/connect', data='{}', content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(StripeEvent.objects.exists())
