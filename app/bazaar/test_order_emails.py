import re
from unittest.mock import Mock, patch

from django.core import mail
from django.test import override_settings

from bazaar.models import VendorPaymentProfile
from bazaar.payments.stripe_service import StripeService
from bazaar.payments.webhooks import route_event
from bazaar.test_access import BazaarFixtures
from commons.models import CommonsItem
from groups.models import GroupDecorator, GroupHasDecorator
from tapestry.models import Location, Place


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   BAZAAR_SHOPFRONT_DOMAIN='shops.example.test', BAZAAR_EMAIL_HASH_KEY='email-tests-only')
class OrderEmailTests(BazaarFixtures):
    def setUp(self):
        super().setUp()
        self.offering.status = 'active'
        self.offering.save()
        self.profile = VendorPaymentProfile.objects.create(sponsor=self.group, stripe_account_id='acct_mail', charges_enabled=True)
        self.place = Place.objects.create(name='Pickup place', hours='Tue–Sat 11–6',
            location=Location.objects.create(address='123 Local Street'))
        CommonsItem.objects.create(sponsor=self.group, place=self.place)
        self.sdk = Mock()
        self.sdk.PaymentIntent.create.return_value = Mock(id='pi_mail', client_secret='checkout_secret')

    def checkout(self):
        with patch.object(StripeService, '_get_stripe', return_value=self.sdk):
            response = self.client.post('/api/bazaar/checkout', {'shop_slug': self.group.slug,
                'offering_slug': self.offering.slug, 'buyer_name': 'Guest Shopper',
                'buyer_email': 'guest-mail@example.test'}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        return response.data

    def succeed(self, event_id='evt_mail'):
        with self.captureOnCommitCallbacks(execute=True):
            route_event({'id': event_id, 'type': 'payment_intent.succeeded', 'account': 'acct_mail',
                'data': {'object': {'id': 'pi_mail', 'latest_charge': 'ch_mail'}}})

    def test_confirmation_and_owner_notice_once_with_separate_guest_read_link(self):
        GroupHasDecorator.objects.create(group=self.group, decorator=GroupDecorator.objects.get(code='has__Location'))
        data = self.checkout()
        with self.assertLogs('bazaar', level='DEBUG') as logs:
            self.succeed()
            self.succeed()
            self.succeed('evt_mail_duplicate_object')
        self.assertEqual(len(mail.outbox), 2)
        buyer = next(item for item in mail.outbox if item.to == ['guest-mail@example.test'])
        self.assertIn('Dear Guest Shopper', buyer.body)
        self.assertIn('123 Local Street', buyer.body)
        self.assertIn('Tue–Sat 11–6', buyer.body)
        token = re.search(r'\?t=([A-Za-z0-9_-]+)', buyer.body).group(1)
        self.assertNotEqual(token, data['guest_access_token'])
        for read_token in (token, data['guest_access_token']):
            self.assertEqual(self.client.get(f"/api/bazaar/checkout/{data['order_id']}?t={read_token}").status_code, 200)
        self.assertTrue(any(item.to == [self.owner.email] for item in mail.outbox))
        self.assertNotIn('guest-mail@example.test', '\n'.join(logs.output))
        params = self.sdk.PaymentIntent.create.call_args.kwargs
        self.assertEqual(params['receipt_email'], 'guest-mail@example.test')
        self.assertNotIn('guest-mail@example.test', str({key: value for key, value in params.items() if key != 'receipt_email'}))

    def test_no_location_capability_omits_private_pickup_details(self):
        self.checkout()
        self.succeed()
        buyer = next(item for item in mail.outbox if item.to == ['guest-mail@example.test'])
        self.assertIn('arrange pickup', buyer.body)
        self.assertNotIn('123 Local Street', buyer.body)
        self.assertNotIn('Tue–Sat 11–6', buyer.body)

    def test_stripe_receipt_flag_can_disable_receipts(self):
        self.profile.send_stripe_receipts = False
        self.profile.save()
        self.checkout()
        self.assertNotIn('receipt_email', self.sdk.PaymentIntent.create.call_args.kwargs)

    def test_pickup_slots_have_safe_defaults(self):
        from bazaar.models import BazaarOrder
        data = self.checkout()
        order = BazaarOrder.objects.get(pk=data['order_id'])
        self.assertEqual(order.fulfilment_method, 'pickup')
        self.assertEqual(order.shipping_address, {})
        self.assertEqual(self.offering.fulfilment_options, ['pickup'])

    def test_mail_retry_keeps_issued_links_and_does_not_repeat_owner_notice(self):
        from bazaar.emails import send_order_emails
        from bazaar.models import BazaarOrder
        data = self.checkout()
        with patch('bazaar.emails.send_mail', side_effect=[RuntimeError('guest-mail@example.test'), 1]) as sender:
            with patch('bazaar.tasks.retry_order_emails.apply_async') as retry:
                with self.assertLogs('bazaar', level='DEBUG') as logs:
                    self.succeed()
                retry.assert_called_once()
        self.assertNotIn('guest-mail@example.test', '\n'.join(logs.output))
        issued = re.search(r'\?t=([A-Za-z0-9_-]+)', sender.call_args_list[0].args[1]).group(1)
        order = BazaarOrder.objects.get(pk=data['order_id'])
        self.assertIsNone(order.buyer_confirmation_sent_at)
        self.assertIsNotNone(order.owner_sale_notice_sent_at)
        self.assertTrue(send_order_emails(order.pk))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['guest-mail@example.test'])
        for token in (issued, data['guest_access_token']):
            self.assertEqual(self.client.get(f'/api/bazaar/checkout/{order.pk}?t={token}').status_code, 200)
