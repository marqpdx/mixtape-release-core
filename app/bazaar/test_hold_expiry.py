from datetime import timedelta
from unittest.mock import Mock, patch

import stripe
from django.utils import timezone

from bazaar.models import BazaarOrder, VendorPaymentProfile
from bazaar.services import OrderService
from bazaar.test_access import BazaarFixtures


class HoldExpiryTests(BazaarFixtures):
    def setUp(self):
        super().setUp()
        self.offering.status = 'active'
        self.offering.save()
        VendorPaymentProfile.objects.create(sponsor=self.group, stripe_account_id='acct_expiry')

    def make_order(self, intent_id, expired=True):
        order = OrderService.create_order(offering=self.offering, buyer=self.buyer)
        order.stripe_payment_intent_id = intent_id
        if expired:
            order.hold_expires_at = timezone.now() - timedelta(seconds=1)
        order.save()
        return order

    def test_expired_intent_is_cancelled_on_the_shop_account_once(self):
        from bazaar.tasks import release_expired_holds
        order = self.make_order('pi_expired')
        sdk = Mock()
        with patch('bazaar.payments.stripe_service.StripeService._get_stripe', return_value=sdk):
            self.assertEqual(release_expired_holds()['released'], 1)
            self.assertEqual(release_expired_holds()['released'], 0)
        sdk.PaymentIntent.cancel.assert_called_once_with('pi_expired', stripe_account='acct_expiry')
        order.refresh_from_db()
        self.assertEqual(order.status, 'cancelled')
        self.assertIsNone(order.hold_expires_at)

    def test_unexpired_hold_is_untouched(self):
        from bazaar.tasks import release_expired_holds
        order = self.make_order('pi_future', expired=False)
        with patch('bazaar.payments.stripe_service.StripeService._get_stripe') as sdk:
            self.assertEqual(release_expired_holds()['released'], 0)
            sdk.assert_not_called()
        order.refresh_from_db()
        self.assertEqual(order.status, 'pending')

    def test_one_stripe_failure_does_not_block_others_and_can_retry(self):
        from bazaar.tasks import release_expired_holds
        first, second = self.make_order('pi_retry'), self.make_order('pi_release')
        sdk = Mock()
        sdk.PaymentIntent.cancel.side_effect = [stripe.APIConnectionError('Temporary failure'), Mock()]
        with patch('bazaar.payments.stripe_service.StripeService._get_stripe', return_value=sdk):
            result = release_expired_holds()
            self.assertEqual(result, {'released': 1, 'failed': 1})
            first.refresh_from_db()
            second.refresh_from_db()
            self.assertEqual(first.status, 'pending')
            self.assertEqual(second.status, 'cancelled')
            sdk.PaymentIntent.cancel.side_effect = None
            self.assertEqual(release_expired_holds()['released'], 1)

    def test_unpaid_expired_order_needs_no_stripe_call(self):
        from bazaar.tasks import release_expired_holds
        order = self.make_order('')
        with patch('bazaar.payments.stripe_service.StripeService._get_stripe') as sdk:
            self.assertEqual(release_expired_holds()['released'], 1)
            sdk.assert_not_called()
        order.refresh_from_db()
        self.assertEqual(order.status, 'cancelled')
