"""Sponsor access, kept independent of Bazaar for promotion to groups/access.py."""

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType

from groups.models import Group


def sponsor_roles(user, sponsor) -> set[str]:
    """Return roles from accepted, active memberships, or ownership of oneself."""
    if not user or not user.is_authenticated or not user.is_active or sponsor is None:
        return set()
    if getattr(sponsor, 'deleted_at', None) is not None:
        return set()
    if isinstance(sponsor, get_user_model()):
        return {'owner'} if sponsor.pk == user.pk else set()
    if not isinstance(sponsor, Group):
        return set()

    memberships = sponsor.memberships.filter(
        member_content_type=ContentType.objects.get_for_model(user),
        member_object_id=user.pk,
        is_active=True, is_pending=False, is_banned=False, is_evicted=False,
        deleted_at__isnull=True,
    )
    return {role for roles in memberships.values_list('roles', flat=True) for role in roles}


def is_sponsor_admin(user, sponsor) -> bool:
    """Offering editing is available to owners, admins and stewards."""
    return bool(sponsor_roles(user, sponsor) & {'owner', 'admin', 'steward'})


def can_manage_sales(user, sponsor) -> bool:
    """The pilot Counter, including all seller money actions, is owner-only."""
    return 'owner' in sponsor_roles(user, sponsor)
