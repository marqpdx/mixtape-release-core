from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import close_old_connections, connection, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from bazaar.constants import OfferingStatus
from bazaar.models import BazaarOffering, BazaarOrder
from bazaar.services import OrderService
from bazaar.services.validation import BazaarValidationError
from bazaar.test_access import BazaarFixtures


class StockTests(BazaarFixtures):
    def setUp(self):
        super().setUp()
        self.offering.status = OfferingStatus.ACTIVE
        self.offering.quantity_available = 1
        self.offering.save()

    def test_second_order_is_refused_while_the_first_holds_the_piece(self):
        first = OrderService.create_order(offering=self.offering, buyer=self.buyer)
        self.assertGreater(first.hold_expires_at, timezone.now() + timedelta(minutes=14))
        with self.assertRaises(BazaarValidationError) as caught:
            OrderService.create_order(offering=self.offering, buyer=self.member)
        self.assertEqual(caught.exception.code, 'offering_on_hold')
        self.offering.refresh_from_db()
        self.assertEqual(self.offering.availability, 'on_hold')

    def test_success_consumes_stock_once_and_clears_the_hold(self):
        from bazaar.payments.stripe_service import StripeService
        order = OrderService.create_order(offering=self.offering, buyer=self.buyer)
        order.stripe_payment_intent_id = 'pi_stock'
        order.save()
        StripeService.handle_payment_success('pi_stock')
        StripeService.handle_payment_success('pi_stock')
        order.refresh_from_db()
        self.offering.refresh_from_db()
        self.assertEqual(self.offering.quantity_available, 0)
        self.assertIsNone(order.hold_expires_at)
        self.assertEqual(self.offering.availability, 'sold')

    def test_failure_cancels_and_releases_the_hold(self):
        from bazaar.payments.stripe_service import StripeService
        order = OrderService.create_order(offering=self.offering, buyer=self.buyer)
        order.stripe_payment_intent_id = 'pi_failed_stock'
        order.save()
        StripeService.handle_payment_failed('pi_failed_stock', 'Card declined')
        order.refresh_from_db()
        self.assertEqual(order.status, 'cancelled')
        self.assertIsNone(order.hold_expires_at)
        self.offering.refresh_from_db()
        self.assertEqual(self.offering.availability, 'available')

    def test_unlimited_service_does_not_run_out(self):
        self.offering.quantity_available = None
        self.offering.save()
        OrderService.create_order(offering=self.offering, buyer=self.buyer)
        OrderService.create_order(offering=self.offering, buyer=self.member)
        self.assertEqual(self.offering.availability, 'unlimited')

    def test_leaf_asset_defaults_to_one_without_a_commons_import(self):
        from commons.models import Leaf
        leaf = Leaf.objects.create(author=self.owner)
        offering = BazaarOffering.objects.create(sponsor=self.group, shape='product',
            asset_content_type=ContentType.objects.get_for_model(Leaf), asset_object_id=leaf.pk)
        self.assertEqual(offering.quantity_available, 1)

    def test_expired_hold_is_not_a_reservation_and_cannot_confirm_late(self):
        order = OrderService.create_order(offering=self.offering, buyer=self.buyer)
        BazaarOrder.objects.filter(pk=order.pk).update(hold_expires_at=timezone.now() - timedelta(seconds=1))
        with self.assertRaises(BazaarValidationError):
            OrderService.confirm_order(order)
        replacement = OrderService.create_order(offering=self.offering, buyer=self.member)
        self.assertNotEqual(replacement.pk, order.pk)
        self.offering.refresh_from_db()
        self.assertEqual(self.offering.quantity_available, 1)


class StockRaceTests(TransactionTestCase):
    serialized_rollback = True

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        # Keep --keepdb usable for subsequent targeted runs after TTC's flush.
        if getattr(connection, '_test_serialized_contents', None):
            ContentType.objects.clear_cache()
            connection.creation.deserialize_db_from_string(connection._test_serialized_contents)

    def test_two_database_transactions_cannot_both_hold_one_piece(self):
        User = get_user_model()
        owner = User.objects.create_user(username='race-stock-owner')
        buyers = [User.objects.create_user(username=f'race-stock-buyer-{i}') for i in range(2)]
        offering = BazaarOffering.objects.create(sponsor=owner, shape='product',
            status='active', price_amount=1000, quantity_available=1)
        gate = Barrier(2)

        def buy(buyer_id):
            close_old_connections()
            try:
                buyer = User.objects.get(pk=buyer_id)
                item = BazaarOffering.objects.get(pk=offering.pk)
                gate.wait(timeout=10)
                try:
                    OrderService.create_order(offering=item, buyer=buyer)
                    return 'held'
                except BazaarValidationError as exc:
                    return exc.code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(buy, [buyer.pk for buyer in buyers]))
        self.assertCountEqual(results, ['held', 'offering_on_hold'])
        self.assertEqual(BazaarOrder.objects.filter(offering=offering).count(), 1)
