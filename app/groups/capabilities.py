"""Read assigned capabilities and one level of catalog implications."""

from django.db.models import Q
from django.utils import timezone

from groups.models import GroupHasDecorator


def group_has_capability(group, code):
    if group is None or group.pk is None or group.deleted_at is not None:
        return False
    return GroupHasDecorator.objects.filter(
        group=group, enabled=True, decorator__is_deprecated=False,
    ).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()),
    ).filter(
        Q(decorator__code=code, decorator__category='capability')
        | Q(decorator__implies__code=code, decorator__implies__category='capability',
            decorator__implies__is_deprecated=False),
    ).exists()
