"""Bazaar Offering and seller permissions."""

from groups.access import sponsor_roles


def is_sponsor_admin(user, sponsor) -> bool:
    """Offering editing is available to owners, admins and stewards."""
    return bool(sponsor_roles(user, sponsor) & {'owner', 'admin', 'steward'})


def can_manage_sales(user, sponsor) -> bool:
    """The pilot Counter, including all seller money actions, is owner-only."""
    return 'owner' in sponsor_roles(user, sponsor)
