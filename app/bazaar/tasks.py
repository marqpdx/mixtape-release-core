"""Bounded local work for Bazaar order lifecycles."""

import logging

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from bazaar.models import BazaarOrder
from bazaar.payments.stripe_service import StripeService, StripeServiceError
from bazaar.services import OrderService

logger = logging.getLogger(__name__)


@shared_task(bind=True, queue='polling', max_retries=5)
def retry_order_emails(self, order_id):
    from bazaar.emails import send_order_emails
    if not send_order_emails(order_id):
        raise self.retry(countdown=60)


@shared_task(queue='polling')
def release_expired_holds():
    now = timezone.now()
    ids = list(BazaarOrder.objects.filter(status='pending', hold_expires_at__lte=now,
        deleted_at__isnull=True).order_by('updated_at', 'pk').values_list('pk', flat=True)[:100])
    released = failed = 0
    for order_id in ids:
        with transaction.atomic():
            order = BazaarOrder.objects.select_for_update(skip_locked=True).filter(
                pk=order_id, status='pending', hold_expires_at__lte=now, deleted_at__isnull=True,
            ).first()
            if order is None:
                continue
            if order.stripe_payment_intent_id:
                try:
                    cancelled = StripeService.cancel_payment_intent(order.stripe_payment_intent_id, order=order)
                except StripeServiceError:
                    cancelled = False
                if not cancelled:
                    failed += 1
                    logger.warning('Expired intent cancellation needs retry for order %s', order.pk)
                    # Rotate failures behind other eligible rows on the next bounded pass.
                    order.save(update_fields=['updated_at'])
                    continue
            OrderService.cancel_order(order, reason='Reservation expired')
            released += 1
    return {'released': released, 'failed': failed}
