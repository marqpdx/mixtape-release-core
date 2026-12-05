# earthlab/api/steward_views.py
#
# A steward's control over who is in a run (course participant experience).
# Listing, adding and dropping enrolments for other members. Self-enrolment
# stays in views.enroll_in_run. Group admins, stewards and staff only; the
# person enrolled must already be a member of the course's group.

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from earthlab.choices import EnrollmentStatus, ProgressStatus
from earthlab.models import Course, CourseRun, Enrollment, Module, ModuleProgress
from groups.models import Group
from groups.services.groups import GroupService

User = get_user_model()


def _steward_context(request, group_slug, course_slug, run_id):
    """(group, course, run) for a steward, or a Response (403/404) to return."""
    group = get_object_or_404(Group, slug=group_slug)
    if not request.user.is_staff:
        membership = GroupService.get_user_membership(group, request.user)
        if not (membership and (membership.is_admin() or membership.is_steward())):
            return Response({'detail': 'Group admin or steward required.'}, status=403)
    ct = ContentType.objects.get_for_model(Group)
    course = get_object_or_404(
        Course, slug=course_slug, sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )
    run = get_object_or_404(CourseRun, id=run_id, course=course, deleted_at__isnull=True)
    return group, course, run


def _serialize_enrollment(e, total_modules):
    done = ModuleProgress.objects.filter(
        enrollment=e, status=ProgressStatus.COMPLETED, module__deleted_at__isnull=True,
    ).count()
    return {
        'id': str(e.id),
        'username': e.user.username,
        'full_name': e.user.get_full_name(),
        'status': e.status,
        'enrolled_at': e.enrolled_at,
        'modules_completed': done,
        'modules_total': total_modules,
    }


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def run_enrollments(request, group_slug, course_slug, run_id):
    """
    GET  /api/earthlab/{group}/courses/{course}/runs/{run}/enrollments
    POST /api/earthlab/{group}/courses/{course}/runs/{run}/enrollments   {"username": "..."}
    """
    ctx = _steward_context(request, group_slug, course_slug, run_id)
    if isinstance(ctx, Response):
        return ctx
    group, course, run = ctx
    total = Module.objects.filter(course=course, deleted_at__isnull=True).count()

    if request.method == 'GET':
        rows = (Enrollment.objects.filter(course_run=run, deleted_at__isnull=True)
                .select_related('user').order_by('enrolled_at'))
        return Response([_serialize_enrollment(e, total) for e in rows])

    username = (request.data.get('username') or '').strip()
    if not username:
        return Response({'error': 'username is required'}, status=400)
    user = User.objects.filter(username__iexact=username).first()
    if user is None:
        return Response({'error': f'No member named "{username}".'}, status=404)
    if not GroupService.get_user_membership(group, user):
        return Response({'error': f'{user.username} is not a member of this group.'}, status=400)

    with transaction.atomic():
        enrollment, created = Enrollment.objects.get_or_create(
            course_run=run, user=user, defaults={'status': EnrollmentStatus.ENROLLED},
        )
        if not created and enrollment.status == EnrollmentStatus.DROPPED:
            enrollment.status = EnrollmentStatus.ENROLLED
            enrollment.save(update_fields=['status'])
            created = True  # re-enrolled counts as a new enrolment for the caller
    return Response(_serialize_enrollment(enrollment, total), status=201 if created else 200)


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def drop_enrollment(request, group_slug, course_slug, run_id, enrollment_id):
    """DELETE …/runs/{run}/enrollments/{enrollment} — marks the enrolment dropped (progress is kept)."""
    ctx = _steward_context(request, group_slug, course_slug, run_id)
    if isinstance(ctx, Response):
        return ctx
    _, course, run = ctx
    enrollment = get_object_or_404(Enrollment, id=enrollment_id, course_run=run, deleted_at__isnull=True)
    enrollment.status = EnrollmentStatus.DROPPED
    enrollment.save(update_fields=['status'])
    total = Module.objects.filter(course=course, deleted_at__isnull=True).count()
    return Response(_serialize_enrollment(enrollment, total))
