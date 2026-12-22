"""One locked refund path for the Counter, cancellations and Connect events."""

import logging

import stripe
from django.db import transaction

from bazaar.models import BazaarOffering, BazaarOrder, BazaarRefund

logger = logging.getLogger(__name__)


class RefundService:
    @staticmethod
    @transaction.atomic
    def apply_total(order, total, *, put_back_on_sale=False):
        from bazaar.payments.stripe_service import StripeServiceError
        locked = BazaarOrder.objects.select_for_update().get(pk=order.pk)
        if type(total) is not int or not 0 <= total <= locked.amount:
            raise StripeServiceError('Invalid refund total.', code='invalid_refund_amount')
        previous = locked.refunded_amount
        locked.refunded_amount = max(previous, total)
        if locked.refunded_amount == locked.amount:
            locked.status = 'cancelled'
            locked.hold_expires_at = None
            if previous < locked.amount and put_back_on_sale and not locked.stock_restocked:
                offering = BazaarOffering.objects.select_for_update().get(pk=locked.offering_id)
                if offering.quantity_available is not None:
                    offering.quantity_available += 1
                    offering.save(update_fields=['quantity_available', 'updated_at'])
                locked.stock_restocked = True
        locked.save(update_fields=['refunded_amount', 'status', 'hold_expires_at', 'stock_restocked', 'updated_at'])
        order.refresh_from_db()
        return order

    @staticmethod
    @transaction.atomic
    def create(order, amount=None, reason='', *, put_back_on_sale=True):
        from bazaar.payments.stripe_service import StripeService, StripeServiceError
        order = BazaarOrder.objects.select_for_update().get(pk=order.pk)
        remaining = order.amount - order.refunded_amount
        amount = remaining if amount is None else amount
        if type(amount) is not int or not 0 < amount <= remaining or type(put_back_on_sale) is not bool:
            raise StripeServiceError('Refund amount must be within the unpaid refund balance.', code='invalid_refund_amount')
        if not order.stripe_payment_intent_id or not (order.stripe_charge_id or order.status in ('confirmed', 'fulfilling', 'delivered', 'completed')):
            raise StripeServiceError('Order has no captured payment to refund.', code='order_not_paid')
        pending = order.refunds.exclude(status__in=['succeeded', 'failed', 'canceled']).first()
        if pending is not None:
            return {'refund_id': pending.stripe_refund_id, 'amount': pending.amount, 'status': pending.status}
        sdk = StripeService._get_stripe()
        try:
            refund = sdk.Refund.create(payment_intent=order.stripe_payment_intent_id,
                amount=amount, reason='requested_by_customer', metadata={'order_id': str(order.pk)},
                stripe_account=StripeService.payment_profile(order).stripe_account_id,
                idempotency_key=f'bazaar-refund-{order.pk}-{order.refunded_amount}-{amount}-{order.refunds.count()}')
        except stripe.StripeError as exc:
            logger.error('Stripe refund failed for order %s (%s)', order.pk, type(exc).__name__)
            raise StripeServiceError('Failed to create refund.', code='refund_failed') from None
        record, created = BazaarRefund.objects.get_or_create(stripe_refund_id=refund.id, defaults={
            'order': order, 'amount': refund.amount, 'status': refund.status,
            'put_back_on_sale': put_back_on_sale,
        })
        if created and record.status == 'succeeded':
            RefundService.apply_total(order, order.refunded_amount + record.amount,
                                      put_back_on_sale=record.put_back_on_sale)
        logger.info('Recorded refund %s for order %s', record.stripe_refund_id, order.pk)
        return {'refund_id': record.stripe_refund_id, 'amount': record.amount, 'status': record.status}

    @staticmethod
    @transaction.atomic
    def handle_charge(charge):
        order = BazaarOrder.objects.select_for_update().get(
            stripe_payment_intent_id=charge.get('payment_intent'), deleted_at__isnull=True)
        # The cumulative amount prevents an API refund's echo from being added twice.
        total = charge.get('amount_refunded', 0)
        put_back = False
        for refund in charge.get('refunds', {}).get('data', []):
            record = order.refunds.filter(stripe_refund_id=refund.get('id')).first()
            if record is not None:
                if record.status != 'succeeded' and refund.get('status') == 'succeeded':
                    put_back = put_back or record.put_back_on_sale
                record.status = refund.get('status', record.status)
                record.save(update_fields=['status'])
        return RefundService.apply_total(order, total, put_back_on_sale=put_back)
