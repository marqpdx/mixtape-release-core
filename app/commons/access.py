"""Leaf ownership permissions, separate from authorship provenance."""

from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from rest_framework.permissions import BasePermission

from groups.access import sponsor_roles
from groups.models import Group


def can_act_for_sponsor(user, sponsor):
    return bool(sponsor_roles(user, sponsor) & {'owner', 'admin', 'steward'})


def can_act_for_leaf(user, leaf):
    return can_act_for_sponsor(user, leaf.sponsor)


def leaf_access_scope(user):
    """List the same sponsorships the object permission accepts."""
    ct = ContentType.objects.get_for_model(user)
    sponsors = [user, *Group.objects.filter(
        memberships__member_content_type=ct, memberships__member_object_id=user.pk,
        deleted_at__isnull=True,
    ).distinct()]
    scope = Q(pk__in=[])
    for sponsor in sponsors:
        if can_act_for_sponsor(user, sponsor):
            scope |= Q(sponsor_content_type=ContentType.objects.get_for_model(sponsor),
                       sponsor_object_id=sponsor.pk)
    return scope


class CanActForLeaf(BasePermission):
    def has_object_permission(self, request, view, obj):
        return can_act_for_leaf(request.user, obj)
