# earthlab/packet_service.py
#
# A Course's Packet (instructor handouts and syllabus) is one curation.Collection with scope "course",
# linked to the Course by a relations.Relationship of type "course_packet" (Course = source,
# Collection = target). No Packet model, no Course column. One active Packet per Course, enforced
# here. puddlejump zz/design-course-packet-2026-12-06.md (P1 to P4).

from django.contrib.contenttypes.models import ContentType
from django.db import transaction

from curation.models import Collection, CollectionItem
from relations.models import Relationship
from relations.service import RelationshipService

PACKET_TYPE = 'course_packet'


def _packet_relationship(course):
    course_ct = ContentType.objects.get_for_model(course.__class__)
    return (
        Relationship.objects
        .filter(
            relationship_type__slug=PACKET_TYPE,
            source_content_type=course_ct, source_object_id=course.pk,
            status=Relationship.STATUS_ACTIVE, deleted_at__isnull=True,
        )
        .order_by('created_at')
        .first()
    )


def get_packet(course):
    """The Course's Packet Collection, or None if it has none yet."""
    rel = _packet_relationship(course)
    if rel is None:
        return None
    return Collection.objects.filter(pk=rel.target_object_id, deleted_at__isnull=True).first()


@transaction.atomic
def ensure_packet(course, user):
    """The Course's Packet, created on first use. Private to the Course's sponsor; learners read it
    only through the participant endpoints, never through Collection visibility (design P3)."""
    # Serialize concurrent first opens of the Packet tab on the Course row.
    type(course).objects.select_for_update().get(pk=course.pk)
    existing = get_packet(course)
    if existing is not None:
        return existing
    collection = Collection.objects.create(
        title=f'{course.title} — Packet',
        sponsor_content_type=course.sponsor_content_type,
        sponsor_object_id=course.sponsor_object_id,
        visibility='private',
        scope='course',
        submitted_by=user,
    )
    RelationshipService.create_relationship(
        type_slug=PACKET_TYPE, source=course, target=collection, created_by=user,
        visibility=Relationship.VISIBILITY_PRIVATE,
    )
    return collection


def visible_items(packet):
    """The items a learner sees, in the steward's order: not hidden, and only kinds the learner page can
    open (a document, an uploaded file, or a folder). Folders are kept so sections group."""
    items = (
        CollectionItem.objects
        .filter(collection=packet, is_hidden=False, deleted_at__isnull=True)
        .select_related('content_type')
        .order_by('order_index', 'created_at')
    )
    return [i for i in items if item_kind(i) is not None]


def item_kind(item):
    """'folder', 'document' (a writing piece), 'file' (a Stackroom source file), or None (not shown)."""
    if item.is_folder:
        return 'folder'
    if item.content_type_id is None and item.content_object_id:
        return 'file'
    if item.content_type_id and item.content_type.model == 'writingpiece':
        return 'document'
    return None


def packet_file_ids(packet):
    """Stackroom source-file ids in the Packet that a learner may download (visible file items)."""
    return {i.content_object_id for i in visible_items(packet) if item_kind(i) == 'file'}


def packet_document(packet, piece_id):
    """A visible document item's WritingPiece, or None."""
    for i in visible_items(packet):
        if item_kind(i) == 'document' and str(i.content_object_id) == str(piece_id):
            return i.content_object
    return None
