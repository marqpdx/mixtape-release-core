"""One release schedule for follow-feed appearances and follower notices."""

from collections import defaultdict
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from fundamentals.models import Follow
from groups.models import Group
from writing.models import LeafPlacement


def follower_zone(user):
    area = getattr(settings, 'COMMONS_AREAS', {}).get(getattr(settings, 'COMMONS_DEFAULT_AREA', 'portland'), {})
    name = getattr(user, 'timezone', None) or area.get('timezone') or settings.TIME_ZONE
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, TypeError):
        return ZoneInfo(settings.TIME_ZONE)


def appearances_for_follow(follow, *, now=None):
    now = now or timezone.now()
    zone = follower_zone(follow.follower)
    cap = follow.daily_cap if isinstance(follow.followed, Group) else None
    placements = LeafPlacement.objects.filter(
        target_content_type=follow.followed_content_type, target_object_id=follow.followed_object_id,
        status='active', deleted_at__isnull=True, leaf__deleted_at__isnull=True,
        leaf__visibility='public', appeared_at__lte=now, appeared_at__gte=follow.created_at,
    ).select_related('leaf', 'leaf__author', 'placed_by').order_by('appeared_at', 'pk')
    used = defaultdict(int)
    results = []
    for placement in placements.iterator(chunk_size=200):
        day = placement.appeared_at.astimezone(zone).date()
        release_day = day
        if cap:
            while used[release_day] >= cap and (release_day - day).days <= 7:
                release_day += timedelta(days=1)
            if (release_day - day).days > 7:
                continue
            used[release_day] += 1
        release_at = max(placement.appeared_at, datetime.combine(release_day, time.min, tzinfo=zone))
        if release_at <= now:
            results.append((placement, release_at))
    return results


@transaction.atomic
def notify_follow(follow_id, *, now=None):
    from activity.models import Action
    from activity.producers import _create_action_and_outbox, _ct, _ensure_activity_type
    now = now or timezone.now()
    follow = Follow.objects.select_for_update().select_related('follower').filter(
        pk=follow_id, deleted_at__isnull=True,
    ).first()
    if follow is None:
        return 0
    zone = follower_zone(follow.follower)
    count = 0
    for placement, release_at in appearances_for_follow(follow, now=now):
        if release_at.astimezone(zone).date() != now.astimezone(zone).date():
            continue
        key = f'follow-appearance:{follow.pk}:{placement.pk}'
        if Action.objects.filter(dedupe_key=key).exists():
            continue
        at = _ensure_activity_type(code='storyline.leaf.published', label='New Storyline Post')
        _create_action_and_outbox(
            actor_content_type=_ct(placement.placed_by), actor_id=str(placement.placed_by_id), actor_label='user',
            object_content_type=_ct(placement.leaf), object_id=str(placement.leaf_id),
            activity_type=at, verb='appeared', activity_code=at.code, channel='activity', priority='normal',
            audience={'type': 'users', 'ids': [str(follow.follower_id)]},
            metadata={'placement_id': str(placement.pk)}, dedupe_key=key, aggregate_key=key,
            occurs_at=release_at,
        )
        count += 1
    return count


def stream_leaves(user, *, now=None):
    """Preserve Leaf payloads, retaining one item per placement appearance."""
    from commons.models import Leaf
    now = now or timezone.now()
    items = []
    member_ids = []
    for follow in Follow.objects.filter(follower=user, deleted_at__isnull=True):
        if isinstance(follow.followed, get_user_model()):
            member_ids.append(follow.followed_object_id)
        for placement, release_at in appearances_for_follow(follow, now=now):
            leaf = placement.leaf
            leaf._feed_appearance = (placement.pk, release_at)
            items.append((release_at, leaf))
    # Existing member posts without placements remain readable during transition.
    legacy = Leaf.objects.filter(author_id__in=member_ids, visibility='public',
        published_at__isnull=False, deleted_at__isnull=True, placements__isnull=True)
    items.extend((leaf.published_at, leaf) for leaf in legacy)
    return [leaf for _, leaf in sorted(items, key=lambda item: item[0], reverse=True)]
