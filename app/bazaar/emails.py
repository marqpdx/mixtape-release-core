"""Order mail contains guest details; logs and task messages never do."""

import logging
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from bazaar.guest_access import new_read_token
from bazaar.models import BazaarOrder

logger = logging.getLogger(__name__)


def pickup_details(order):
    from commons.models import CommonsItem
    from commons.services import validate_shop_place
    from groups.capabilities import group_has_capability
    from groups.models import Group
    group = order.vendor
    fallback = 'The shop will be in touch to arrange pickup.'
    if not isinstance(group, Group) or not group_has_capability(group, 'has__Location'):
        return fallback
    entries = list(CommonsItem.objects.filter(sponsor_content_type=order.offering.sponsor_content_type,
        sponsor_object_id=group.pk, deleted_at__isnull=True).select_related('place__location')[:2])
    if len(entries) != 1 or entries[0].place is None:
        return fallback
    item = entries[0]
    if item.place.deleted_at or item.place.location.deleted_at:
        return fallback
    try:
        validate_shop_place(item)
    except ValidationError:
        return fallback
    return f'Pickup: {item.place.location.address}\nHours: {item.place.hours}'


def owner_emails(order):
    from groups.models import Group
    vendor = order.vendor
    User = get_user_model()
    if isinstance(vendor, User):
        return [vendor.email] if vendor.email else []
    if not isinstance(vendor, Group):
        return []
    ids = vendor.memberships.filter(member_content_type=ContentType.objects.get_for_model(User),
        roles__contains=['owner'], is_active=True, is_pending=False, is_banned=False,
        is_evicted=False, deleted_at__isnull=True).values_list('member_object_id', flat=True)
    return list(User.objects.filter(pk__in=ids, is_active=True).exclude(email='').values_list('email', flat=True).distinct())


def send_order_emails(order_id):
    failed = False
    with transaction.atomic():
        order = BazaarOrder.objects.select_for_update(of=('self',)).select_related('buyer', 'offering__sponsor_content_type').get(pk=order_id)
        if order.status in ('pending', 'cancelled'):
            return True
        if order.buyer_confirmation_sent_at is None:
            address = order.buyer.email if order.buyer_id else order.buyer_email
            if address:
                body = f'Dear {order.buyer_name},\n\nYour order is confirmed.\n{pickup_details(order)}'
                if not order.buyer_id:
                    domain = getattr(settings, 'BAZAAR_SHOPFRONT_DOMAIN', '')
                    if not domain or '/' in domain or any(char.isspace() for char in domain):
                        logger.error('Guest confirmation domain unavailable for order %s', order.pk)
                        failed = True
                        address = None
                    else:
                        token, digest = new_read_token()
                        order.guest_email_token_hashes.append(digest)
                        body += f'\n\nRead your order: https://{domain}/order/{order.pk}?{urlencode({"t": token})}'
                if address:
                    try:
                        send_mail('Your shop order is confirmed', body, settings.DEFAULT_FROM_EMAIL, [address], fail_silently=False)
                    except Exception as exc:
                        failed = True
                        logger.warning('Buyer confirmation needs retry for order %s (%s)', order.pk, type(exc).__name__)
                    else:
                        order.buyer_confirmation_sent_at = timezone.now()
        if order.owner_sale_notice_sent_at is None:
            recipients = owner_emails(order)
            if recipients:
                try:
                    send_mail('A new shop sale', f'A new order for {order.offering.title}.\nOrder {order.pk}',
                              settings.DEFAULT_FROM_EMAIL, recipients, fail_silently=False)
                except Exception as exc:
                    failed = True
                    logger.warning('Owner sale notice needs retry for order %s (%s)', order.pk, type(exc).__name__)
                else:
                    order.owner_sale_notice_sent_at = timezone.now()
        # Commit newly issued hashes even when SMTP fails: a delivered link remains valid on retry.
        order.save(update_fields=['guest_email_token_hashes', 'buyer_confirmation_sent_at', 'owner_sale_notice_sent_at', 'updated_at'])
    return not failed


def deliver_order_emails(order_id):
    if not send_order_emails(order_id):
        from bazaar.tasks import retry_order_emails
        retry_order_emails.apply_async(args=[str(order_id)], countdown=60)
