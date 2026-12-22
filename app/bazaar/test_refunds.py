from unittest.mock import Mock, patch
from datetime import timedelta
import stripe

from django.utils import timezone

from bazaar.models import VendorPaymentProfile
from bazaar.payments.stripe_service import StripeService
from bazaar.services import OrderService
from bazaar.test_access import BazaarFixtures


class RefundTests(BazaarFixtures):
    def setUp(self):
        super().setUp()
        VendorPaymentProfile.objects.create(sponsor=self.group, stripe_account_id='acct_refunds', charges_enabled=True)
        self.offering.quantity_available = 0
        self.offering.save()
        self.order.status = 'confirmed'
        self.order.stripe_payment_intent_id = 'pi_refund'
        self.order.stripe_charge_id = 'ch_refund'
        self.order.save()
        self.sdk = Mock()
        self.sdk.Refund.create.return_value = Mock(id='re_full', amount=2500, status='succeeded')
        self.client.force_authenticate(self.owner)

    def refund(self, **kwargs):
        with patch.object(StripeService, '_get_stripe', return_value=self.sdk):
            return self.client.post('/api/bazaar/payments/refund', {'order_id': str(self.order.pk), **kwargs}, format='json')

    def deliver(self, total, event_id='evt_refund'):
        from bazaar.payments.webhooks import route_event
        route_event({'id': event_id, 'type': 'charge.refunded', 'account': 'acct_refunds',
                     'data': {'object': {'id': 'ch_refund', 'payment_intent': 'pi_refund',
                                        'amount_refunded': total, 'amount_captured': 2500,
                                        'refunded': total == 2500}}})

    def test_full_refund_restocks_once_and_echo_webhook_is_harmless(self):
        self.assertEqual(self.refund().status_code, 200)
        self.deliver(2500)
        self.deliver(2500, 'evt_refund_again')
        self.order.refresh_from_db()
        self.offering.refresh_from_db()
        self.assertEqual(self.order.status, 'cancelled')
        self.assertEqual(self.order.refunded_amount, 2500)
        self.assertEqual(self.offering.quantity_available, 1)
        params = self.sdk.Refund.create.call_args.kwargs
        self.assertEqual(params['stripe_account'], 'acct_refunds')

    def test_partial_refund_leaves_stock_and_cumulative_webhook_does_not_double_count(self):
        self.sdk.Refund.create.return_value = Mock(id='re_partial', amount=500, status='succeeded')
        self.assertEqual(self.refund(amount=500).status_code, 200)
        self.deliver(500)
        self.order.refresh_from_db()
        self.offering.refresh_from_db()
        self.assertEqual(self.order.status, 'confirmed')
        self.assertEqual(self.order.refunded_amount, 500)
        self.assertEqual(self.offering.quantity_available, 0)

    def test_dashboard_refund_does_not_restock(self):
        self.deliver(2500)
        self.order.refresh_from_db()
        self.offering.refresh_from_db()
        self.assertEqual(self.order.status, 'cancelled')
        self.assertEqual(self.order.refunded_amount, 2500)
        self.assertEqual(self.offering.quantity_available, 0)

    def test_full_refund_can_leave_stock_off_sale(self):
        self.assertEqual(self.refund(put_back_on_sale=False).status_code, 200)
        self.offering.refresh_from_db()
        self.assertEqual(self.offering.quantity_available, 0)

    def test_admin_is_refused_and_invalid_amounts_never_call_stripe(self):
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.refund().status_code, 403)
        self.client.force_authenticate(self.owner)
        for amount in (0, -1, 2501, True, 'nope'):
            self.assertEqual(self.refund(amount=amount).status_code, 400)
        self.sdk.Refund.create.assert_not_called()

    def test_cancelling_paid_order_refunds_through_same_service(self):
        with patch.object(StripeService, '_get_stripe', return_value=self.sdk):
            OrderService.cancel_order(self.order, reason='Cancelled by owner')
        self.sdk.Refund.create.assert_called_once()
        self.offering.refresh_from_db()
        self.assertEqual(self.offering.quantity_available, 1)

    def test_guest_refund_does_not_log_email_or_send_it_in_metadata(self):
        self.order.buyer = None
        self.order.buyer_name = 'Guest'
        self.order.buyer_email = 'private-buyer@example.test'
        self.order.save()
        with self.assertLogs('bazaar', level='DEBUG') as logs:
            self.assertEqual(self.refund(reason='private-buyer@example.test').status_code, 200)
            self.deliver(2500)
        self.assertNotIn(self.order.buyer_email, '\n'.join(logs.output))
        self.assertNotIn(self.order.buyer_email, str(self.sdk.mock_calls))

    def test_late_payment_after_expiry_is_refunded_without_restocking(self):
        self.order.status = 'pending'
        self.order.hold_expires_at = timezone.now() - timedelta(seconds=1)
        self.order.save()
        with patch.object(StripeService, '_get_stripe', return_value=self.sdk):
            StripeService.handle_payment_success('pi_refund', 'ch_refund')
        self.order.refresh_from_db()
        self.offering.refresh_from_db()
        self.assertEqual(self.order.status, 'cancelled')
        self.assertEqual(self.order.refunded_amount, 2500)
        self.assertEqual(self.offering.quantity_available, 0)

    def test_pending_refund_reuses_request_and_later_completion_preserves_restock_choice(self):
        from bazaar.services.refund_service import RefundService
        self.sdk.Refund.create.return_value = Mock(id='re_pending', amount=2500, status='pending')
        self.assertEqual(self.refund().status_code, 200)
        self.assertEqual(self.refund().status_code, 200)
        self.sdk.Refund.create.assert_called_once()
        RefundService.handle_charge({'payment_intent': 'pi_refund', 'amount_refunded': 2500,
            'refunds': {'data': [{'id': 're_pending', 'status': 'succeeded'}]}})
        self.offering.refresh_from_db()
        self.assertEqual(self.offering.quantity_available, 1)

    def test_failed_late_refund_leaves_event_retryable(self):
        from bazaar.models import StripeEvent
        from bazaar.payments.webhooks import route_event
        self.order.status = 'cancelled'
        self.order.save()
        self.sdk.Refund.create.side_effect = stripe.APIConnectionError('private-buyer@example.test')
        event = {'id': 'evt_late_retry', 'type': 'payment_intent.succeeded', 'account': 'acct_refunds',
                 'data': {'object': {'id': 'pi_refund', 'latest_charge': 'ch_refund'}}}
        with patch.object(StripeService, '_get_stripe', return_value=self.sdk):
            with self.assertRaises(RuntimeError), self.assertLogs('bazaar', level='DEBUG') as logs:
                route_event(event)
            self.assertFalse(StripeEvent.objects.filter(event_id='evt_late_retry').exists())
            self.assertNotIn('private-buyer@example.test', '\n'.join(logs.output))
            self.sdk.Refund.create.side_effect = None
            route_event(event)
        self.order.refresh_from_db()
        self.assertEqual(self.order.refunded_amount, 2500)
