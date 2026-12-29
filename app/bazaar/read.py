"""Narrow public commerce read: no orders, buyers or provider references."""

from django.contrib.contenttypes.models import ContentType
from bazaar.models import BazaarOffering


def offering_for_asset(asset):
    if getattr(asset, 'deleted_at', None) is not None or getattr(asset, 'visibility', 'public') != 'public':
        return None
    sponsor_ct = getattr(asset, 'sponsor_content_type_id', None)
    sponsor_id = getattr(asset, 'sponsor_object_id', None)
    if sponsor_ct is None or sponsor_id is None:
        return None
    offering = BazaarOffering.objects.filter(
        asset_content_type=ContentType.objects.get_for_model(asset), asset_object_id=asset.pk,
        sponsor_content_type_id=sponsor_ct, sponsor_object_id=sponsor_id,
        status='active', visibility='public', deleted_at__isnull=True,
    ).first()
    if offering is None:
        return None
    return {'slug': offering.slug, 'price': offering.effective_price, 'currency': offering.currency,
            'availability': offering.availability, 'fulfilment_options': offering.fulfilment_options}
