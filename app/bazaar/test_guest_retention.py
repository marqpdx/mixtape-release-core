from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.db import IntegrityError, transaction
from django.utils import timezone

from bazaar.models import BazaarOrder
from bazaar.services import OrderService
from bazaar.test_access import BazaarFixtures


class GuestRetentionTests(BazaarFixtures):
    def setUp(self):
        super().setUp()
        clock = patch('bazaar.tasks.timezone.now', return_value=datetime(2026, 6, 15, tzinfo=UTC))
        clock.start()
        self.addCleanup(clock.stop)

    def make_guest(self, **changes):
        now = timezone.now()
        fields = dict(offering=self.offering, amount=2500, currency='USD', buyer=None,
            buyer_name='Guest Shopper', buyer_email='old-guest@example.test', buyer_email_hash='retained-email-hash',
            guest_access_token_hash='checkout-token-hash', guest_email_token_hashes=['email-token-hash'],
            shipping_address={'address': 'Private address'}, status='completed',
            completed_at=now.replace(year=now.year - 2) - timedelta(days=1),
            stripe_payment_intent_id='pi_retained', stripe_charge_id='ch_retained',
            offering_snapshot={'price_amount': 2500, 'title': 'Original piece'})
        fields.update(changes)
        return BazaarOrder.objects.create(**fields)

    def test_old_guest_details_clear_once_and_financial_facts_remain(self):
        from bazaar.tasks import clear_guest_buyer_details
        order = self.make_guest()
        facts = {field: getattr(order, field) for field in (
            'amount', 'currency', 'status', 'stripe_payment_intent_id', 'stripe_charge_id',
            'offering_snapshot', 'buyer_email_hash', 'completed_at', 'refunded_amount', 'stock_restocked')}
        with patch('bazaar.payments.stripe_service.StripeService._get_stripe') as sdk:
            self.assertEqual(clear_guest_buyer_details(), 1)
            self.assertEqual(clear_guest_buyer_details(), 0)
            sdk.assert_not_called()
        order.refresh_from_db()
        for field, expected in facts.items():
            self.assertEqual(getattr(order, field), expected)
        for field in ('buyer_name', 'buyer_email', 'guest_access_token_hash'):
            self.assertEqual(getattr(order, field), '')
        self.assertEqual(order.guest_email_token_hashes, [])
        self.assertEqual(order.shipping_address, {})
        self.assertIsNotNone(order.buyer_details_cleared_at)

    def test_recent_guest_and_old_member_and_open_orders_keep_contact_details(self):
        from bazaar.tasks import clear_guest_buyer_details
        now = timezone.now()
        recent = self.make_guest(completed_at=now.replace(year=now.year - 2) + timedelta(days=1))
        member = self.make_guest(buyer=self.buyer)
        open_order = self.make_guest(status='pending')
        self.assertEqual(clear_guest_buyer_details(), 0)
        for order in (recent, member, open_order):
            order.refresh_from_db()
            self.assertEqual(order.buyer_email, 'old-guest@example.test')
            self.assertIsNone(order.buyer_details_cleared_at)

    def test_completion_stamps_retention_clock(self):
        self.order.status = 'delivered'
        self.order.save()
        now = timezone.now()
        with patch('bazaar.services.order_service.timezone.now', return_value=now):
            OrderService.complete_order(self.order)
        self.order.refresh_from_db()
        self.assertEqual(self.order.completed_at, now)

    def test_constraint_requires_full_clearance_when_no_identity_remains(self):
        order = self.make_guest()
        with self.assertRaises(IntegrityError), transaction.atomic():
            BazaarOrder.objects.filter(pk=order.pk).update(buyer_email='', buyer_details_cleared_at=timezone.now())

    def test_exact_two_year_boundary_is_retained(self):
        from bazaar.tasks import clear_guest_buyer_details
        now = timezone.now()
        self.make_guest(completed_at=now.replace(year=now.year - 2))
        with patch('bazaar.tasks.timezone.now', return_value=now):
            self.assertEqual(clear_guest_buyer_details(), 0)

    def test_leap_day_uses_calendar_years(self):
        from bazaar.tasks import clear_guest_buyer_details
        old = self.make_guest(completed_at=datetime(2026, 2, 27, tzinfo=UTC))
        boundary = self.make_guest(completed_at=datetime(2026, 2, 28, tzinfo=UTC))
        with patch('bazaar.tasks.timezone.now', return_value=datetime(2028, 2, 29, tzinfo=UTC)):
            self.assertEqual(clear_guest_buyer_details(), 1)
        old.refresh_from_db()
        boundary.refresh_from_db()
        self.assertEqual(old.buyer_email, '')
        self.assertNotEqual(boundary.buyer_email, '')
