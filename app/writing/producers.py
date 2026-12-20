# writing/producers.py
"""
Activity producers for Leaf/Storyline events.

- Leaf published → notify followers
- Follow created → notify target user
- Leaf comment → notify leaf author
"""
from __future__ import annotations

from django.utils import timezone

from activity.producers import (
    _create_action_and_outbox,
    _ct,
    _ensure_activity_type,
    _id,
)


def on_leaf_appeared(placement):
    """Notify followers of the target when a placement becomes active."""
    from django.contrib.auth import get_user_model
    if placement.status != 'active' or placement.appeared_at is None:
        return
    leaf, author = placement.leaf, placement.placed_by

    # Get users who follow this author — they should see the notification
    from fundamentals.models import Follow
    follower_ids = list(
        Follow.objects.filter(
            following_id=placement.target_object_id,
            deleted_at__isnull=True,
        ).values_list("follower_id", flat=True)
    ) if placement.target_content_type.model_class() == get_user_model() else []

    if not follower_ids:
        return

    at = _ensure_activity_type(
        code="storyline.leaf.published",
        label="New Storyline Post",
        default_channel="activity",
        default_priority="normal",
        suppressible=True,
    )
    _create_action_and_outbox(
        actor_content_type=_ct(author),
        actor_id=_id(author),
        actor_label="user",
        object_content_type=_ct(leaf),
        object_id=_id(leaf),
        activity_type=at,
        verb="appeared",
        activity_code=at.code,
        channel="activity",
        priority=at.default_priority,
        audience={"type": "users", "ids": [str(uid) for uid in follower_ids]},
        metadata={"leaf_kind": leaf.kind, "is_reference": leaf.is_reference,
                  "placement_id": str(placement.pk)},
        dedupe_key=f"leaf-appeared:{placement.pk}",
        aggregate_key=f"leaf-appeared:{placement.pk}",
        occurs_at=placement.appeared_at,
    )


def on_follow_created(*, follower, target):
    """Notify a user when someone follows them."""
    at = _ensure_activity_type(
        code="social.follow.created",
        label="New Follower",
        default_channel="in_app",
        default_priority="normal",
        suppressible=True,
    )
    _create_action_and_outbox(
        actor_content_type=_ct(follower),
        actor_id=_id(follower),
        actor_label="user",
        object_content_type=_ct(follower),
        object_id=_id(follower),
        activity_type=at,
        audience_type="users",
        audience_ids=[str(target.id)],
        context={},
    )


def on_writing_published(*, piece, group):
    """Notify group members when a WritingPiece is published to the group."""
    at = _ensure_activity_type(
        code="writing.piece.published",
        label="New Writing Published",
        default_channel="in_app",
        default_priority="normal",
        suppressible=True,
    )
    _create_action_and_outbox(
        actor_content_type=_ct(piece.author),
        actor_id=_id(piece.author),
        actor_label="user",
        object_content_type=_ct(piece),
        object_id=_id(piece),
        context_content_type=_ct(group),
        context_id=_id(group),
        activity_type=at,
        verb="published",
        activity_code=at.code,
        channel=at.default_channel,
        priority=at.default_priority,
        metadata={"piece_slug": piece.slug, "title": piece.title or ""},
        dedupe_key=f"{at.code}:{_ct(piece).model}:{_id(piece)}",
        aggregate_key=f"writing:{_ct(group).pk}:{_id(group)}:{timezone.now():%Y%m%d}",
        audience={"type": "group_members", "group_id": _id(group), "exclude_actor": True},
        occurs_at=timezone.now(),
    )


def on_leaf_comment_created(*, comment, leaf):
    """Notify leaf author when someone comments on their Leaf."""
    # Don't notify if commenting on own leaf
    if comment.author_id == leaf.author_id:
        return

    at = _ensure_activity_type(
        code="storyline.leaf.comment",
        label="New Comment on Storyline Post",
        default_channel="in_app",
        default_priority="normal",
        suppressible=True,
    )
    _create_action_and_outbox(
        actor_content_type=_ct(comment.author),
        actor_id=_id(comment.author),
        actor_label="user",
        object_content_type=_ct(comment),
        object_id=_id(comment),
        activity_type=at,
        audience_type="users",
        audience_ids=[str(leaf.author_id)],
        context={"leaf_id": str(leaf.id)},
    )
