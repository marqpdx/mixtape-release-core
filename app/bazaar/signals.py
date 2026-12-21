"""Claim guest purchases only after persisted inbox verification."""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.dispatch import receiver

from accounts.signals import email_verified
from bazaar.guest_access import email_hash
from bazaar.models import BazaarOrder


@receiver(email_verified, dispatch_uid='bazaar.claim_verified_guest_orders')
def claim_guest_orders(sender, user, **kwargs):
    if not getattr(settings, 'BAZAAR_EMAIL_HASH_KEY', ''):
        return
    verified = get_user_model().objects.filter(pk=user.pk, email_verified=True, is_active=True).first()
    if verified is None or not verified.email:
        return
    BazaarOrder.objects.filter(buyer__isnull=True, buyer_email_hash=email_hash(verified.email),
                               deleted_at__isnull=True).update(buyer=verified)
