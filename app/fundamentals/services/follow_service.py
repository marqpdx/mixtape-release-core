# fundamentals/services/follow_service.py

from django.db import transaction
from django.utils import timezone
from django.contrib.contenttypes.models import ContentType
from django.contrib.auth import get_user_model
from groups.models import Group

from fundamentals.models import Follow


class FollowError(Exception):
    pass


@transaction.atomic
def follow_target(*, follower, target, daily_cap=None):
    """Create a follow relationship. Idempotent."""
    if isinstance(target, get_user_model()) and follower.pk == target.pk:
        raise FollowError("Cannot follow yourself.")
    if daily_cap is not None and (not isinstance(daily_cap, int) or daily_cap < 1):
        raise FollowError("A daily cap must be a positive integer.")

    follow, created = Follow.objects.get_or_create(
        follower=follower,
        followed_content_type=ContentType.objects.get_for_model(target),
        followed_object_id=target.pk,
        defaults={'following': target if isinstance(target, get_user_model()) else None,
                  'daily_cap': (5 if daily_cap is None else daily_cap) if isinstance(target, Group) else None},
    )
    if follow.deleted_at is not None:
        follow.deleted_at = None
        follow.save(update_fields=['deleted_at', 'updated_at'])
    return follow, created


def follow_user(*, follower, target):
    return follow_target(follower=follower, target=target)


@transaction.atomic
def unfollow_user(*, follower, target):
    """Remove a follow relationship via soft delete."""
    deleted_count = Follow.objects.filter(
        follower=follower,
        followed_content_type=ContentType.objects.get_for_model(target),
        followed_object_id=target.pk,
        deleted_at__isnull=True,
    ).update(deleted_at=timezone.now())
    return deleted_count > 0


def get_following_ids(user):
    """Return list of user IDs the user follows (for Streams query)."""
    return list(
        Follow.objects.filter(
            follower=user,
            deleted_at__isnull=True,
            followed_content_type=ContentType.objects.get_for_model(get_user_model()),
        ).values_list("followed_object_id", flat=True)
    )


def get_followers_count(user):
    return Follow.objects.filter(followed_content_type=ContentType.objects.get_for_model(user),
                                 followed_object_id=user.pk, deleted_at__isnull=True).count()


def get_following_count(user):
    return Follow.objects.filter(follower=user, deleted_at__isnull=True).count()


def is_following(*, follower, target):
    return Follow.objects.filter(
        follower=follower, followed_content_type=ContentType.objects.get_for_model(target),
        followed_object_id=target.pk, deleted_at__isnull=True,
    ).exists()
