import hashlib
import hmac
from unittest.mock import Mock, patch

import stripe
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import override_settings

from bazaar.models import BazaarOrder, VendorPaymentProfile
from bazaar.test_access import BazaarFixtures


@override_settings(BAZAAR_EMAIL_HASH_KEY='guest-tests-only')
class GuestCheckoutTests(BazaarFixtures):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.offering.status = 'active'
        self.offering.save()
        VendorPaymentProfile.objects.create(sponsor=self.group, stripe_account_id='acct_guest', charges_enabled=True)
        self.sdk = Mock()
        self.sdk.PaymentIntent.create.return_value = Mock(id='pi_guest', client_secret='checkout_secret')

    def checkout(self, **changes):
        data = {'shop_slug': self.group.slug, 'offering_slug': self.offering.slug,
                'buyer_name': 'Guest Shopper', 'buyer_email': 'Guest@Example.test'}
        data.update(changes)
        return self.client.post('/api/bazaar/checkout', data, format='json')

    def test_guest_checkout_and_read_are_private_and_read_only(self):
        with self.assertLogs('bazaar', level='DEBUG') as logs:
            with patch('bazaar.payments.stripe_service.StripeService._get_stripe', return_value=self.sdk):
                response = self.checkout()
        self.assertEqual(response.status_code, 201, response.content)
        order = BazaarOrder.objects.get(pk=response.data['order_id'])
        token = response.data['guest_access_token']
        self.assertIsNone(order.buyer_id)
        self.assertEqual(order.buyer_name, 'Guest Shopper')
        self.assertEqual(order.buyer_email, 'guest@example.test')
        self.assertEqual(order.guest_access_token_hash, hashlib.sha256(token.encode()).hexdigest())
        self.assertNotIn(token, str(order.__dict__))
        expected = hmac.new(b'guest-tests-only', b'guest@example.test', hashlib.sha256).hexdigest()
        self.assertEqual(order.buyer_email_hash, expected)
        params = self.sdk.PaymentIntent.create.call_args.kwargs
        self.assertEqual(params['metadata']['buyer_email_hash'], expected)
        self.assertNotIn('buyer_id', params['metadata'])
        self.assertNotIn('guest@example.test', str({key: value for key, value in params.items() if key != 'receipt_email'}).lower())
        self.assertNotIn('guest@example.test', '\n'.join(logs.output).lower())
        path = f'/api/bazaar/checkout/{order.pk}?t={token}'
        read = self.client.get(path)
        self.assertEqual(read.status_code, 200, read.content)
        for secret in ('client_secret', 'buyer_email', 'vendor_note', 'guest_access_token_hash'):
            self.assertNotIn(secret, read.data)
        self.assertEqual(self.client.get(f'/api/bazaar/checkout/{order.pk}?t=wrong').status_code, 404)
        self.assertEqual(self.client.get(f'/api/bazaar/checkout/{order.pk}').status_code, 404)
        for action_path, data in ((f'/api/bazaar/orders/{order.pk}/action?t={token}', {'action': 'cancel'}),
                                  (f'/api/bazaar/payments/refund?t={token}', {'order_id': str(order.pk)})):
            self.assertIn(self.client.post(action_path, data).status_code, (401, 403))

    def test_missing_key_fails_closed_and_leaves_no_hold(self):
        before = BazaarOrder.objects.count()
        with override_settings(BAZAAR_EMAIL_HASH_KEY=''):
            with patch('bazaar.payments.stripe_service.StripeService._get_stripe') as sdk:
                response = self.checkout()
                sdk.assert_not_called()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'email_hash_key_not_configured')
        self.assertEqual(BazaarOrder.objects.count(), before)

    def test_payment_webhooks_do_not_log_guest_email_or_persist_raw_payload(self):
        from bazaar.payments.webhooks import route_event
        from bazaar.models import StripeEvent
        with self.assertLogs('bazaar', level='DEBUG') as logs:
            with patch('bazaar.payments.stripe_service.StripeService._get_stripe', return_value=self.sdk):
                first = self.checkout()
                self.sdk.PaymentIntent.create.return_value = Mock(id='pi_guest_failed', client_secret='other_secret')
                second = self.checkout()
            for event_id, kind, intent in (
                ('evt_guest_success', 'payment_intent.succeeded', 'pi_guest'),
                ('evt_guest_failed', 'payment_intent.payment_failed', 'pi_guest_failed'),
            ):
                route_event({'id': event_id, 'type': kind, 'account': 'acct_guest',
                             'data': {'object': {'id': intent, 'latest_charge': 'ch_guest',
                                               'last_payment_error': {'message': 'guest@example.test'}}}})
        self.assertNotIn('guest@example.test', '\n'.join(logs.output).lower())
        self.assertNotIn('guest@example.test', str(list(StripeEvent.objects.values())).lower())
        self.assertNotEqual(BazaarOrder.objects.get(pk=first.data['order_id']).status, 'pending')
        self.assertEqual(BazaarOrder.objects.get(pk=second.data['order_id']).status, 'cancelled')

    def test_separate_email_token_keeps_checkout_link_valid(self):
        from bazaar.guest_access import new_read_token
        with patch('bazaar.payments.stripe_service.StripeService._get_stripe', return_value=self.sdk):
            response = self.checkout()
        order = BazaarOrder.objects.get(pk=response.data['order_id'])
        email_token, digest = new_read_token()
        order.guest_email_token_hashes = [digest]
        order.save(update_fields=['guest_email_token_hashes'])
        for token in (email_token, response.data['guest_access_token']):
            self.assertEqual(self.client.get(f'/api/bazaar/checkout/{order.pk}?t={token}').status_code, 200)

    def test_payment_creation_failure_rolls_back_guest_and_hold_without_logging_email(self):
        before = BazaarOrder.objects.count()
        self.sdk.PaymentIntent.create.side_effect = stripe.APIConnectionError('guest@example.test provider error')
        with self.assertLogs('bazaar', level='DEBUG') as logs:
            with patch('bazaar.payments.stripe_service.StripeService._get_stripe', return_value=self.sdk):
                response = self.checkout()
        self.assertEqual(response.status_code, 400)
        self.assertNotIn('guest@example.test', '\n'.join(logs.output))
        self.assertNotIn('guest@example.test', str(response.data))
        self.assertEqual(BazaarOrder.objects.count(), before)

    def test_guest_requires_name_and_valid_email(self):
        for changes in ({'buyer_name': ''}, {'buyer_email': ''}, {'buyer_email': 'invalid'}):
            with self.subTest(changes=changes):
                self.assertEqual(self.checkout(**changes).status_code, 400)

    def test_order_requires_member_or_guest_email_in_database(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            BazaarOrder.objects.create(offering=self.offering, amount=2500, buyer_name='Nobody')

    @override_settings(BAZAAR_GUEST_CHECKOUT_RATE='1/min')
    def test_anonymous_checkout_has_named_throttle(self):
        self.assertEqual(self.checkout(buyer_name='').status_code, 400)
        self.assertEqual(self.checkout(buyer_name='').status_code, 429)

    def test_token_read_has_named_throttle(self):
        with patch('bazaar.payments.stripe_service.StripeService._get_stripe', return_value=self.sdk):
            response = self.checkout()
        with override_settings(BAZAAR_GUEST_READ_RATE='1/min'):
            path = f"/api/bazaar/checkout/{response.data['order_id']}?t=wrong"
            self.assertEqual(self.client.get(path).status_code, 404)
            self.assertEqual(self.client.get(path).status_code, 429)
