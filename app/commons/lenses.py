"""Geographic Lens reads through the Place/Location boundary."""

from django.conf import settings
from .models import Leaf


def area_leaves(area_slug=None):
    area_slug = area_slug or settings.COMMONS_DEFAULT_AREA
    area = settings.COMMONS_AREAS.get(area_slug)
    if area is None:
        raise ValueError('Unknown Commons area.')
    qs = Leaf.objects.filter(
        state=Leaf.STATE_CLOSED, library_only=False, visibility='public', deleted_at__isnull=True,
        place__deleted_at__isnull=True, place__location__deleted_at__isnull=True,
    )
    if area.get('placeholder', False):
        return qs.none()
    (south, west), (north, east) = area['bounds']
    return qs.filter(
        place__location__latitude__gte=south, place__location__latitude__lte=north,
        place__location__longitude__gte=west, place__location__longitude__lte=east,
    ).select_related('author', 'place__location').order_by('-published_at', '-created_at')
