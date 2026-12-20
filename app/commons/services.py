# commons/services.py

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone

from .models import CommonsItem


def validate_shop_place(item):
    from django.core.exceptions import ValidationError
    from groups.models import Group
    from groups.capabilities import group_has_capability
    if not item.place_id:
        return
    others = CommonsItem.objects.filter(place_id=item.place_id, deleted_at__isnull=True).exclude(
        sponsor_content_type_id=item.sponsor_content_type_id, sponsor_object_id=item.sponsor_object_id,
    ).exclude(pk=item.pk)
    sponsor = item.sponsor
    if isinstance(sponsor, Group) and group_has_capability(sponsor, 'has__Location') and others.exists():
        raise ValidationError({'place': 'A public shop needs its own Place, not a shared Place.'})
    for other in others:
        if isinstance(other.sponsor, Group) and group_has_capability(other.sponsor, 'has__Location'):
            raise ValidationError({'place': 'This Place belongs to another public shop.'})


@transaction.atomic
def set_group_place(*, group, place, user):
    from django.core.exceptions import ValidationError
    from .access import can_act_for_sponsor
    if not can_act_for_sponsor(user, group):
        raise ValidationError('Only Group administrators can set its Place.')
    type(group).objects.select_for_update().get(pk=group.pk)
    entries = list(CommonsItem.objects.filter(
        sponsor_content_type=ContentType.objects.get_for_model(group), sponsor_object_id=group.pk,
        deleted_at__isnull=True,
    )[:2])
    if len(entries) > 1:
        raise ValidationError('The pilot requires one map entry for this shop.')
    item = entries[0] if entries else capture_item(user=user, sponsor=group, title=group.title)
    item.place = place
    item.save()
    return item


User = get_user_model()


@transaction.atomic
def capture_item(user, source_url="", title="", why_recommended="", sponsor=None):
    """
    Create a new CommonsItem. It exists once captured (D5) -- no curation
    pipeline or approval gate. Sponsor defaults to the submitting user if
    not provided.
    """
    if sponsor is None:
        sponsor = user

    item = CommonsItem()
    item.title = title or source_url
    item.source_url = source_url
    item.why_recommended = why_recommended
    item.recommended_by = user
    item.submitted_by = user
    item.author = user
    item.set_sponsor(sponsor)
    item.published_at = timezone.now()
    item.save()
    return item


FILAMENT_VERB_SLUG_MAP = {
    "founded_by": "founded-by",
    "located_in": "located-in",
    "collaborates_with": "collaborates-with",
    "teaches_at": "teaches-at",
    "inspired_by": "inspired-by",
    "affiliated_with": "affiliated-with",
    "program_of": "program-of",
}


@transaction.atomic
def create_filament(source, target, relation_type, note="", created_by=None):
    """Create a commons-domain Relationship between two CommonsItems."""
    from relations.service import RelationshipService
    slug = FILAMENT_VERB_SLUG_MAP.get(relation_type, relation_type)
    return RelationshipService.create_relationship(
        type_slug=slug,
        source=source,
        target=target,
        created_by=created_by,
        notes=note,
    )
