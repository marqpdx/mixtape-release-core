# earthlab/api/participant_views.py
#
# The learner's side of EarthLab (course participant experience, Slice 1).
# Authoring stays in views.py. Every endpoint here requires the caller to be
# enrolled in the cohort (enrolled or completed; a completed enrolment is an
# alumnus and keeps reading), and never returns an unpublished course.

from django.contrib.contenttypes.models import ContentType
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from earthlab.choices import CourseStatus, EnrollmentStatus, LessonStatus, ProgressStatus
from earthlab.models import Course, Cohort, Enrollment, Lesson, LessonProgress, Module, ModuleProgress
from groups.models import Group
from threadworks.sponsor_access import cohort_forum

LEARNER_STATUSES = [EnrollmentStatus.ENROLLED, EnrollmentStatus.COMPLETED]


def _module_counts(enrollment, course):
    total = Module.objects.filter(course=course, deleted_at__isnull=True).count()
    done = ModuleProgress.objects.filter(
        enrollment=enrollment, status=ProgressStatus.COMPLETED,
        module__course=course, module__deleted_at__isnull=True,
    ).count()
    return total, done


def _learner_enrollment(user, group_slug, course_slug, cohort_id):
    """The caller's live enrolment in this cohort, or a 404 (never a hint that the course exists)."""
    group = get_object_or_404(Group, slug=group_slug)
    ct = ContentType.objects.get_for_model(Group)
    course = get_object_or_404(
        Course, slug=course_slug, status=CourseStatus.PUBLISHED,
        sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )
    cohort = get_object_or_404(Cohort, id=cohort_id, course=course, deleted_at__isnull=True)
    enrollment = get_object_or_404(
        Enrollment, cohort=cohort, user=user, status__in=LEARNER_STATUSES,
        deleted_at__isnull=True,
    )
    return group, course, cohort, enrollment


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def my_enrollments(request):
    """GET /api/earthlab/me/enrollments — the caller's courses across groups."""
    group_ct = ContentType.objects.get_for_model(Group)
    enrollments = (
        Enrollment.objects
        .filter(user=request.user, status__in=LEARNER_STATUSES, deleted_at__isnull=True,
                cohort__deleted_at__isnull=True, cohort__course__deleted_at__isnull=True,
                cohort__course__status=CourseStatus.PUBLISHED)
        .select_related('cohort', 'cohort__course')
        .order_by('-enrolled_at')
    )
    out = []
    for e in enrollments:
        cohort, course = e.cohort, e.cohort.course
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
            'cohort': {'id': str(cohort.id), 'title': cohort.title, 'status': cohort.status,
                    'start_date': cohort.start_date, 'end_date': cohort.end_date},
            'modules_total': total,
            'modules_completed': done,
        })
    return Response(out)


def _lesson_progress_map(enrollment):
    ct = ContentType.objects.get_for_model(Lesson)
    return {
        lp.lesson_object_id: lp
        for lp in LessonProgress.objects.filter(enrollment=enrollment, lesson_content_type=ct)
    }


def _course_lessons(course):
    """Published, live lessons placed in this course's modules, in course order (module, then lesson order)."""
    modules = list(Module.objects.filter(course=course, deleted_at__isnull=True).order_by('order_index', 'created_at'))
    rank = {m.id: i for i, m in enumerate(modules)}
    lessons = Lesson.objects.filter(
        module__in=modules, status=LessonStatus.PUBLISHED, deleted_at__isnull=True,
    ).select_related('module')
    ordered = sorted(lessons, key=lambda l: (rank[l.module_id], l.module_order, l.title))
    return modules, ordered


def _serialize_learner_lesson_row(l, lp):
    return {
        'id': str(l.id), 'slug': l.slug, 'title': l.title, 'summary': l.summary,
        'estimated_duration': l.estimated_duration,
        'status': lp.status if lp else ProgressStatus.NOT_STARTED,
    }


def _serialize_learner_module(m, progress, lessons=()):
    return {
        'id': str(m.id),
        'title': m.title,
        'order_index': m.order_index,
        'summary': m.summary,
        'audience': m.audience,
        'expectations': m.expectations or [],
        'span': m.span,
        'span_amount': float(m.span_amount) if m.span_amount is not None else None,
        'span_unit': m.span_unit,
        'label_word': m.label_word,
        'effort_hours': float(m.effort_hours) if m.effort_hours is not None else None,
        # content_pointer is an authoring reference (it can name canon a learner cannot open): not returned.
        'status': progress.status if progress else ProgressStatus.NOT_STARTED,
        'started_at': progress.started_at if progress else None,
        'completed_at': progress.completed_at if progress else None,
        'lessons': list(lessons),
    }


def _packet_rows(course):
    """The Course Packet's visible items, as the learner page lists them (empty when there is no Packet)."""
    from earthlab import packet_service
    from earthlab.api.packet_views import _serialize_item
    packet = packet_service.get_packet(course)
    return [_serialize_item(i) for i in packet_service.visible_items(packet)] if packet else []


def learner_payload(group, course, modules, lessons, *, cohort=None, enrollment=None, progress=None, lesson_progress=None):
    """What a learner's course page shows, as a function of a course's tree (its modules and lessons).

    The tree comes from live rows today (cohort_learn and the steward preview); an Edition's snapshot
    will feed the same function later (puddlejump zz/plan-course-edit-preview-surface-2026-12-08.md, 3.3).
    With no enrolment there is no progress: every week reads not-started and nothing is written.
    """
    progress = progress or {}
    lesson_progress = lesson_progress or {}
    by_module = {}
    for l in lessons:
        by_module.setdefault(l.module_id, []).append(_serialize_learner_lesson_row(l, lesson_progress.get(l.id)))
    items = [_serialize_learner_module(m, progress.get(m.id), by_module.get(m.id, ())) for m in modules]
    done = sum(1 for i in items if i['status'] == ProgressStatus.COMPLETED)
    next_module = next((i for i in items if i['status'] != ProgressStatus.COMPLETED), None)
    forum = cohort_forum(cohort) if cohort else None   # None unless the steward opted this Cohort in to a Forum
    return {
        'group': {'slug': group.slug, 'title': group.title},
        'course': {'id': str(course.id), 'title': course.title, 'slug': course.slug,
                   'summary': course.summary, 'body': course.body,
                   'learning_objectives': course.learning_objectives,
                   'estimated_duration': course.estimated_duration},
        'cohort': ({'id': str(cohort.id), 'title': cohort.title, 'status': cohort.status,
                    'start_date': cohort.start_date, 'end_date': cohort.end_date,
                    'forum_slug': forum.slug if forum else None}
                   if cohort else
                   {'id': None, 'title': 'Preview', 'status': None, 'start_date': None, 'end_date': None, 'forum_slug': None}),
        'enrollment': ({'id': str(enrollment.id), 'status': enrollment.status} if enrollment else None),
        'packet': _packet_rows(course),
        'modules': items,
        'modules_total': len(items),
        'modules_completed': done,
        'next_module_id': next_module['id'] if next_module else None,
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def cohort_learn(request, group_slug, course_slug, cohort_id):
    """GET /api/earthlab/{group}/courses/{course}/cohorts/{cohort}/learn — the learner's cohort page."""
    group, course, cohort, enrollment = _learner_enrollment(request.user, group_slug, course_slug, cohort_id)
    modules, lessons = _course_lessons(course)
    return Response(learner_payload(
        group, course, modules, lessons, cohort=cohort, enrollment=enrollment,
        progress={p.module_id: p for p in ModuleProgress.objects.filter(enrollment=enrollment)},
        lesson_progress=_lesson_progress_map(enrollment),
    ))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def course_preview_learn(request, group_slug, course_slug):
    """GET /api/earthlab/{group}/courses/{course}/preview/learn — the course as a learner sees it, for a steward.

    Steward-only (a plain member, or a non-member, gets the same 404 as a missing course). Works on a
    draft or published course; needs no enrolment and has no progress. Only published lessons show, as
    for learners; `preview.hidden_lessons` counts the ones a learner would not see yet.
    """
    from earthlab.api.views import _is_steward   # authoring helper; imported late to keep this module's imports light
    group = get_object_or_404(Group, slug=group_slug)
    if not _is_steward(request.user, group):
        raise Http404
    ct = ContentType.objects.get_for_model(Group)
    course = get_object_or_404(
        Course, slug=course_slug, sponsor_content_type=ct, sponsor_object_id=group.id, deleted_at__isnull=True,
    )
    modules, lessons = _course_lessons(course)
    data = learner_payload(group, course, modules, lessons)
    placed = Lesson.objects.filter(module__in=modules, deleted_at__isnull=True).count()
    data['preview'] = {'course_status': course.status, 'hidden_lessons': placed - len(lessons)}
    return Response(data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def set_module_progress(request, group_slug, course_slug, cohort_id, module_id):
    """POST …/cohorts/{cohort}/modules/{module}/progress  body {"status": "in_progress"|"completed"|"not_started"}"""
    _, course, _, enrollment = _learner_enrollment(request.user, group_slug, course_slug, cohort_id)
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


def _course_lesson_or_404(course, lesson_slug):
    _, ordered = _course_lessons(course)
    for i, l in enumerate(ordered):
        if l.slug == lesson_slug:
            return l, ordered, i
    from django.http import Http404
    raise Http404


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def cohort_lesson(request, group_slug, course_slug, cohort_id, lesson_slug):
    """GET …/cohorts/{cohort}/lessons/{lesson_slug} — one lesson's content for an enrolled learner."""
    _, course, _, enrollment = _learner_enrollment(request.user, group_slug, course_slug, cohort_id)
    lesson, ordered, i = _course_lesson_or_404(course, lesson_slug)
    lp = _lesson_progress_map(enrollment).get(lesson.id)
    nav = lambda l: {'slug': l.slug, 'title': l.title} if l else None
    return Response({
        'id': str(lesson.id), 'slug': lesson.slug, 'title': lesson.title, 'summary': lesson.summary,
        'body': lesson.body, 'tiptap_json': lesson.tiptap_json,
        'estimated_duration': lesson.estimated_duration,
        'module': {'id': str(lesson.module_id), 'title': lesson.module.title},
        'status': lp.status if lp else ProgressStatus.NOT_STARTED,
        'previous': nav(ordered[i - 1]) if i > 0 else None,
        'next': nav(ordered[i + 1]) if i + 1 < len(ordered) else None,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def set_lesson_progress(request, group_slug, course_slug, cohort_id, lesson_slug):
    """POST …/cohorts/{cohort}/lessons/{lesson_slug}/progress  body {"status": "in_progress"|"completed"|"not_started"}"""
    _, course, _, enrollment = _learner_enrollment(request.user, group_slug, course_slug, cohort_id)
    lesson, _, _ = _course_lesson_or_404(course, lesson_slug)
    status = request.data.get('status')
    if status not in {ProgressStatus.NOT_STARTED, ProgressStatus.IN_PROGRESS, ProgressStatus.COMPLETED}:
        return Response({'error': 'status must be not_started, in_progress or completed'}, status=400)
    now = timezone.now()
    ct = ContentType.objects.get_for_model(Lesson)
    lp, _ = LessonProgress.objects.get_or_create(
        enrollment=enrollment, lesson_content_type=ct, lesson_object_id=lesson.id)
    lp.status = status
    if status == ProgressStatus.NOT_STARTED:
        lp.started_at = lp.completed_at = None
    else:
        lp.started_at = lp.started_at or now
        lp.completed_at = now if status == ProgressStatus.COMPLETED else None
    lp.save()
    return Response({'lesson_slug': lesson.slug, 'status': lp.status, 'completed_at': lp.completed_at})
