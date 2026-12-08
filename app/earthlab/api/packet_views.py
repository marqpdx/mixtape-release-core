# earthlab/api/packet_views.py
#
# The Course Packet's endpoints (instructor handouts and syllabus).
#   Steward:  GET / POST  .../courses/{course}/packet   (peek / open it, creating on first use; items are then
#             managed with the existing Collection API on the returned collection id)
#   Learner:  GET .../cohorts/{cohort}/packet                         the visible items, in order
#             GET .../cohorts/{cohort}/packet/documents/{piece_id}    one document's content
#             GET .../cohorts/{cohort}/packet/files/{file_id}/download  one file's bytes
# Learner access is the lesson rule (enrolled or alumnus of the Cohort), never Collection.visibility, and a
# file or document is served only if it is in this Course's Packet and not hidden. The Collection download
# proxy is not used: it answers 403 to a learner who is not a Group member.
# puddlejump zz/design-course-packet-2026-12-06.md.

from uuid import UUID

from django.contrib.contenttypes.models import ContentType
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status as drf_status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from earthlab import packet_service
from earthlab.api.participant_views import _learner_enrollment
from earthlab.models import Course
from groups.models import Group
from stackroom_client import StackroomClientError, download_source_file


def _steward_course(request, group_slug, course_slug):
    from earthlab.api.views import _is_steward   # authoring helper, as in participant_views
    group = get_object_or_404(Group, slug=group_slug)
    if not _is_steward(request.user, group):
        raise Http404
    ct = ContentType.objects.get_for_model(Group)
    return get_object_or_404(
        Course, slug=course_slug, sponsor_content_type=ct, sponsor_object_id=group.id, deleted_at__isnull=True,
    )


def _packet_summary(packet):
    if packet is None:
        return {'collection_id': None, 'item_count': 0}
    return {'collection_id': str(packet.id), 'item_count': len(packet_service.visible_items(packet)),
            'all_item_count': packet.items.filter(deleted_at__isnull=True).count()}


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def course_packet(request, group_slug, course_slug):
    """Steward: GET peeks at the Packet (collection_id is null until it is opened); POST opens it."""
    course = _steward_course(request, group_slug, course_slug)
    if request.method == 'POST':
        packet = packet_service.ensure_packet(course, request.user)
        return Response(_packet_summary(packet), status=drf_status.HTTP_200_OK)
    return Response(_packet_summary(packet_service.get_packet(course)))


def _serialize_item(item):
    kind = packet_service.item_kind(item)
    row = {
        'id': item.id, 'kind': kind, 'title': item.title, 'order_index': item.order_index,
        'parent_id': item.parent_id, 'section_title': item.section_title, 'notes': item.notes,
    }
    if kind == 'document':
        row['document_id'] = str(item.content_object_id)
        row['title'] = item.title or getattr(item.content_object, 'title', '') or 'Document'
    elif kind == 'file':
        row['file_id'] = str(item.content_object_id)
        row['title'] = item.title or 'File'
    return row


def _learner_packet(request, group_slug, course_slug, cohort_id):
    _, course, _, _ = _learner_enrollment(request.user, group_slug, course_slug, cohort_id)
    packet = packet_service.get_packet(course)
    if packet is None:
        raise Http404
    return packet


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def cohort_packet(request, group_slug, course_slug, cohort_id):
    """A learner's view of the Course Packet. An empty list, not a 404, when no Packet exists yet."""
    _, course, _, _ = _learner_enrollment(request.user, group_slug, course_slug, cohort_id)
    packet = packet_service.get_packet(course)
    items = [_serialize_item(i) for i in packet_service.visible_items(packet)] if packet else []
    return Response({'title': packet.title if packet else '', 'items': items})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def cohort_packet_document(request, group_slug, course_slug, cohort_id, piece_id):
    packet = _learner_packet(request, group_slug, course_slug, cohort_id)
    piece = packet_service.packet_document(packet, piece_id)
    if piece is None:
        raise Http404
    return Response({'id': str(piece.id), 'title': piece.title, 'summary': getattr(piece, 'summary', ''),
                     'body_json': piece.body_json})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def cohort_packet_file_download(request, group_slug, course_slug, cohort_id, file_id: UUID):
    packet = _learner_packet(request, group_slug, course_slug, cohort_id)
    if file_id not in packet_service.packet_file_ids(packet):
        raise Http404
    try:
        content, headers = download_source_file(file_id)
    except StackroomClientError as exc:
        if exc.status_code == 404:
            raise Http404
        return Response({'detail': 'The file could not be fetched.'}, status=drf_status.HTTP_502_BAD_GATEWAY)
    response = HttpResponse(content, content_type=headers.get('content-type', 'application/octet-stream'))
    if headers.get('content-disposition'):
        response['Content-Disposition'] = headers['content-disposition']
    return response
