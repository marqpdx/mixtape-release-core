# earthlab/api/participant_views.py
#
# The learner's side of EarthLab (course participant experience, Slice 1).
# Authoring stays in views.py. Every endpoint here requires the caller to be
# enrolled in the run (enrolled or completed; a completed enrolment is an
# alumnus and keeps reading), and never returns an unpublished course.

from django.contrib.contenttypes.models import ContentType
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from earthlab.choices import CourseStatus, EnrollmentStatus, ProgressStatus
from earthlab.models import Course, CourseRun, Enrollment, Module, ModuleProgress
from groups.models import Group

LEARNER_STATUSES = [EnrollmentStatus.ENROLLED, EnrollmentStatus.COMPLETED]


def _module_counts(enrollment, course):
    total = Module.objects.filter(course=course, deleted_at__isnull=True).count()
    done = ModuleProgress.objects.filter(
        enrollment=enrollment, status=ProgressStatus.COMPLETED,
        module__course=course, module__deleted_at__isnull=True,
    ).count()
    return total, done


def _learner_enrollment(user, group_slug, course_slug, run_id):
    """The caller's live enrolment in this run, or a 404 (never a hint that the course exists)."""
    group = get_object_or_404(Group, slug=group_slug)
    ct = ContentType.objects.get_for_model(Group)
    course = get_object_or_404(
        Course, slug=course_slug, status=CourseStatus.PUBLISHED,
        sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )
    run = get_object_or_404(CourseRun, id=run_id, course=course, deleted_at__isnull=True)
    enrollment = get_object_or_404(
        Enrollment, course_run=run, user=user, status__in=LEARNER_STATUSES,
        deleted_at__isnull=True,
    )
    return group, course, run, enrollment


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def my_enrollments(request):
    """GET /api/earthlab/me/enrollments — the caller's courses across groups."""
    group_ct = ContentType.objects.get_for_model(Group)
    enrollments = (
        Enrollment.objects
        .filter(user=request.user, status__in=LEARNER_STATUSES, deleted_at__isnull=True,
                course_run__deleted_at__isnull=True, course_run__course__deleted_at__isnull=True,
                course_run__course__status=CourseStatus.PUBLISHED)
        .select_related('course_run', 'course_run__course')
        .order_by('-enrolled_at')
    )
    out = []
    for e in enrollments:
        run, course = e.course_run, e.course_run.course
        group = None
        if course.sponsor_content_type_id == group_ct.id:
            group = Group.objects.filter(id=course.sponsor_object_id).only('slug', 'title').first()
        total, done = _module_counts(e, course)
        out.append({
            'enrollment_id': str(e.id),
            'enrollment_status': e.status,
            'group': {'slug': group.slug, 'title': group.title} if group else None,
            'course': {'id': str(course.id), 'title': course.title, 'slug': course.slug,
                       'summary': course.summary},
            'run': {'id': str(run.id), 'title': run.title, 'status': run.status,
                    'start_date': run.start_date, 'end_date': run.end_date},
            'modules_total': total,
            'modules_completed': done,
        })
    return Response(out)


def _serialize_learner_module(m, progress):
    return {
        'id': str(m.id),
        'title': m.title,
        'order_index': m.order_index,
        'summary': m.summary,
        'audience': m.audience,
        'expectations': m.expectations or [],
        'span': m.span,
        'effort_hours': float(m.effort_hours) if m.effort_hours is not None else None,
        # content_pointer is an authoring reference (it can name canon a learner cannot open): not returned.
        'status': progress.status if progress else ProgressStatus.NOT_STARTED,
        'started_at': progress.started_at if progress else None,
        'completed_at': progress.completed_at if progress else None,
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def run_learn(request, group_slug, course_slug, run_id):
    """GET /api/earthlab/{group}/courses/{course}/runs/{run}/learn — the learner's run page."""
    group, course, run, enrollment = _learner_enrollment(request.user, group_slug, course_slug, run_id)
    modules = list(Module.objects.filter(course=course, deleted_at__isnull=True).order_by('order_index'))
    progress = {p.module_id: p for p in ModuleProgress.objects.filter(enrollment=enrollment)}
    items = [_serialize_learner_module(m, progress.get(m.id)) for m in modules]
    done = sum(1 for i in items if i['status'] == ProgressStatus.COMPLETED)
    next_module = next((i for i in items if i['status'] != ProgressStatus.COMPLETED), None)
    return Response({
        'group': {'slug': group.slug, 'title': group.title},
        'course': {'id': str(course.id), 'title': course.title, 'slug': course.slug,
                   'summary': course.summary, 'body': course.body,
                   'learning_objectives': course.learning_objectives,
                   'estimated_duration': course.estimated_duration},
        'run': {'id': str(run.id), 'title': run.title, 'status': run.status,
                'start_date': run.start_date, 'end_date': run.end_date},
        'enrollment': {'id': str(enrollment.id), 'status': enrollment.status},
        'modules': items,
        'modules_total': len(items),
        'modules_completed': done,
        'next_module_id': next_module['id'] if next_module else None,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def set_module_progress(request, group_slug, course_slug, run_id, module_id):
    """POST …/runs/{run}/modules/{module}/progress  body {"status": "in_progress"|"completed"|"not_started"}"""
    _, course, _, enrollment = _learner_enrollment(request.user, group_slug, course_slug, run_id)
    module = get_object_or_404(Module, id=module_id, course=course, deleted_at__isnull=True)
    status = request.data.get('status')
    if status not in {ProgressStatus.NOT_STARTED, ProgressStatus.IN_PROGRESS, ProgressStatus.COMPLETED}:
        return Response({'error': 'status must be not_started, in_progress or completed'}, status=400)

    now = timezone.now()
    progress, _ = ModuleProgress.objects.get_or_create(enrollment=enrollment, module=module)
    progress.status = status
    if status == ProgressStatus.NOT_STARTED:
        progress.started_at = None
        progress.completed_at = None
    else:
        progress.started_at = progress.started_at or now
        progress.completed_at = now if status == ProgressStatus.COMPLETED else None
    progress.save()

    total, done = _module_counts(enrollment, course)
    return Response({
        'module_id': str(module.id), 'status': progress.status,
        'started_at': progress.started_at, 'completed_at': progress.completed_at,
        'modules_total': total, 'modules_completed': done,
    })
