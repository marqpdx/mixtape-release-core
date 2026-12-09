# earthlab/api/views.py

from decimal import Decimal, InvalidOperation

from django.contrib.contenttypes.models import ContentType
from django.db import models, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from earthlab.models import Course, Module, Lesson, CourseItem, Cohort, Enrollment, LessonProgress
from earthlab.choices import EnrollmentEligibility, ProgressStatus
from groups.models import Group
from groups.services.groups import GroupService
from curation.models import Collection
from threadworks.sponsor_access import archive_cohort_forum, cohort_forum, create_cohort_forum


_ELIGIBILITY_VALUES = {v for v, _ in EnrollmentEligibility.choices}
_ELIGIBILITY_ERROR = {'error': 'enrollment_eligibility must be "group_members" or "any_member".'}


def _truthy(value):
    return value in (True, 'true', 'True', 1, '1')


def _group_and_ct(group_slug):
    group = get_object_or_404(Group, slug=group_slug)
    ct = ContentType.objects.get_for_model(Group)
    return group, ct


def _serialize_course(c):
    return {
        'id': str(c.id),
        'title': c.title,
        'slug': c.slug,
        'summary': c.summary,
        'body': c.body,
        'status': c.status,
        'difficulty_level': c.difficulty_level,
        'delivery_type': c.delivery_type,
        'enrollment_eligibility': c.enrollment_eligibility,
        'cohorts_may_override': c.cohorts_may_override,
        'estimated_duration': c.estimated_duration,
        'learning_objectives': c.learning_objectives,
        'flow_mode': c.flow_mode,
        'ignored': c.ignored or [],
        'created_at': c.created_at,
        'updated_at': c.updated_at,
    }


def _serialize_course_with_items(c):
    data = _serialize_course(c)
    items = CourseItem.objects.filter(course=c).order_by('position')
    data['items'] = []
    for item in items:
        obj = item.content_object
        data['items'].append({
            'id': str(item.id),
            'position': item.position,
            'section_title': item.section_title,
            'content_type': item.content_type.model,
            'content_id': str(item.content_object_id),
            'content_title': getattr(obj, 'title', '') if obj else '',
            'content_slug': getattr(obj, 'slug', '') if obj else '',
            'estimated_duration': getattr(obj, 'estimated_duration', None) if obj else None,
        })
    return data


def _serialize_lesson(l):
    return {
        'id': str(l.id),
        'title': l.title,
        'slug': l.slug,
        'summary': l.summary,
        'body': l.body,
        'status': l.status,
        'difficulty_level': l.difficulty_level,
        'estimated_duration': l.estimated_duration,
        'tiptap_json': l.tiptap_json,
        'module_id': str(l.module_id) if l.module_id else None,
        'module_order': l.module_order,
        'created_at': l.created_at,
        'updated_at': l.updated_at,
    }


def _resolve_module(group, module_id):
    """(module, error) for a lesson's module link: it must belong to a live course of this group."""
    if module_id in (None, ''):
        return None, None
    ct = ContentType.objects.get_for_model(Group)
    module = Module.objects.filter(
        id=module_id, deleted_at__isnull=True,
        course__sponsor_content_type=ct, course__sponsor_object_id=group.id,
        course__deleted_at__isnull=True,
    ).first()
    if module is None:
        return None, 'module_id is not a module of a course in this group'
    return module, None


def _next_module_order(module):
    last = Lesson.objects.filter(module=module, deleted_at__isnull=True).aggregate(m=models.Max('module_order'))['m']
    return (last or 0) + 1


# ============================================================================
# Course endpoints
# ============================================================================

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def list_or_create_courses(request, group_slug):
    """
    GET  /api/earthlab/{group_slug}/courses — list courses
    POST /api/earthlab/{group_slug}/courses — create course
    """
    group, ct = _group_and_ct(group_slug)

    if request.method == 'GET':
        courses = Course.objects.filter(
            sponsor_content_type=ct,
            sponsor_object_id=group.id,
            deleted_at__isnull=True,
        ).order_by('-updated_at')
        q = (request.query_params.get('q') or '').strip()
        if q:
            courses = courses.filter(
                models.Q(title__icontains=q) | models.Q(summary__icontains=q) | models.Q(body__icontains=q)
            )
        return Response([_serialize_course(c) for c in courses])

    # POST — create
    eligibility = request.data.get('enrollment_eligibility', EnrollmentEligibility.GROUP_MEMBERS)
    if eligibility not in _ELIGIBILITY_VALUES:
        return Response(_ELIGIBILITY_ERROR, status=400)
    with transaction.atomic():
        course = Course(
            title=request.data.get('title', ''),
            summary=request.data.get('summary', ''),
            body=request.data.get('body', ''),
            status=request.data.get('status', 'draft'),
            difficulty_level=request.data.get('difficulty_level', ''),
            delivery_type=request.data.get('delivery_type', 'self_paced'),
            enrollment_eligibility=eligibility,
            cohorts_may_override=_truthy(request.data.get('cohorts_may_override')),
            estimated_duration=request.data.get('estimated_duration'),
            learning_objectives=request.data.get('learning_objectives', []),
            author=request.user,
            submitted_by=request.user,
        )
        course.set_sponsor(group)
        course.save()

    # Fire activity producer
    try:
        from earthlab.producers import on_earthlab_course_updated
        on_earthlab_course_updated(course=course, group=group, actor_user=request.user)
    except Exception:
        pass

    return Response(_serialize_course(course), status=201)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def import_course(request, group_slug):
    """
    POST /api/earthlab/{group_slug}/courses/import — read a scaffold and show the plan; with
    {"apply": true}, create the draft Course, its Modules and (from a lean bundle) its Lessons.
    Body, one of:
      {"markdown": "<scaffold text>", "apply": false}              the YAML scaffold
      {"files": {"course-x.md": "...", "module-y.md": "...", "lesson-z.md": "..."}, "apply": false}
                                                                   a lean bundle (earthlab/lean_bundle.py);
                                                                   the sponsor is this group, the steward you
    Preview writes nothing. Apply refuses a red plan, a sponsor other than this group, and a
    course that already exists (delete it first to reimport).
    """
    from pathlib import Path
    from earthlab.provisioning import (
        ApplyRefused, Finding, RED, apply_plan, build_plan, parse_scaffold_text, plan_to_dict,
        scaffold_from_bundle,
    )
    group, _ = _group_and_ct(group_slug)
    files = request.data.get('files')
    if files is not None:
        if (not isinstance(files, dict) or not files
                or not all(isinstance(k, str) and isinstance(v, str) for k, v in files.items())):
            return Response({'error': 'files must be an object of {filename: markdown text}'}, status=400)
        scaffold = scaffold_from_bundle(files, sponsor_slug=group.slug)
    else:
        text = request.data.get('markdown')
        if not isinstance(text, str) or not text.strip():
            return Response({'error': 'markdown (or files) is required'}, status=400)
        scaffold = parse_scaffold_text(text, Path('/nonexistent') / 'import.md')
    plan = build_plan(scaffold, submitter_username=request.user.username, check_pointers=False)
    if plan.group is not None and plan.group.id != group.id:
        plan.findings.append(Finding(RED, 'sponsor', f"the scaffold names group:{plan.group.slug}, not this group"))
        plan.state = RED
    data = plan_to_dict(plan)
    if request.data.get('apply') is not True:
        return Response(data)
    try:
        result = apply_plan(plan, user=request.user)
    except ApplyRefused as exc:
        data['error'] = str(exc)
        return Response(data, status=409)
    try:
        from earthlab.producers import on_earthlab_course_updated
        on_earthlab_course_updated(course=result['course'], group=group, actor_user=request.user)
    except Exception:
        pass
    data['course'] = _serialize_course(result['course'])
    data['modules_created'] = result['modules']
    data['lessons_created'] = result['lessons']
    data['not_applied'] = result['skipped']
    return Response(data, status=201)


def _course_for(group_slug, course_slug):
    group, ct = _group_and_ct(group_slug)
    course = get_object_or_404(
        Course, slug=course_slug, sponsor_content_type=ct,
        sponsor_object_id=group.id, deleted_at__isnull=True,
    )
    return group, course


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def course_scaffold(request, group_slug, course_slug):
    """GET .../courses/{slug}/scaffold — the record as scaffold markdown (course level)."""
    from earthlab.provisioning import course_to_scaffold_text
    group, course = _course_for(group_slug, course_slug)
    ignored = [i for i in request.query_params.getlist('ignored') if i] or (course.ignored or [])
    return Response({'markdown': course_to_scaffold_text(course, group, ignored)})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def course_preview(request, group_slug, course_slug):
    """
    POST .../courses/{slug}/preview — dry-run readiness of the record. Writes nothing.
    Body (optional): {"ignored": ["delivery", ...]}
    """
    from pathlib import Path
    from earthlab.provisioning import (
        build_plan, course_to_scaffold_text, parse_scaffold_text, plan_to_dict,
    )
    group, course = _course_for(group_slug, course_slug)
    if 'ignored' in request.data:
        ignored = request.data.get('ignored') or []
        if not isinstance(ignored, list):
            ignored = []
    else:
        ignored = course.ignored or []
    text = course_to_scaffold_text(course, group, ignored)
    scaffold = parse_scaffold_text(text, Path('/nonexistent') / f'{course.slug}.md')
    plan = build_plan(scaffold, submitter_username=request.user.username, record_exists_ok=True)
    data = plan_to_dict(plan)
    data['markdown'] = text
    return Response(data)


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def course_detail(request, group_slug, course_slug):
    """
    GET    /api/earthlab/{group_slug}/courses/{course_slug}
    PATCH  /api/earthlab/{group_slug}/courses/{course_slug}
    DELETE /api/earthlab/{group_slug}/courses/{course_slug}
    """
    group, ct = _group_and_ct(group_slug)
    course = get_object_or_404(
        Course,
        slug=course_slug,
        sponsor_content_type=ct,
        sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )

    if request.method == 'GET':
        return Response(_serialize_course_with_items(course))

    if request.method == 'PATCH':
        allowed = [
            'title', 'summary', 'body', 'status', 'difficulty_level',
            'delivery_type', 'estimated_duration', 'learning_objectives',
        ]
        if request.data.get('enrollment_eligibility', EnrollmentEligibility.GROUP_MEMBERS) not in _ELIGIBILITY_VALUES:
            return Response(_ELIGIBILITY_ERROR, status=400)
        with transaction.atomic():
            for field in allowed:
                if field in request.data:
                    setattr(course, field, request.data[field])
            if 'enrollment_eligibility' in request.data:
                course.enrollment_eligibility = request.data['enrollment_eligibility']
            if 'cohorts_may_override' in request.data:
                course.cohorts_may_override = _truthy(request.data['cohorts_may_override'])
            if 'ignored' in request.data:
                ign = request.data['ignored']
                course.ignored = [str(i) for i in ign] if isinstance(ign, list) else []
            course.save()

        # Fire activity producer
        try:
            from earthlab.producers import on_earthlab_course_updated
            on_earthlab_course_updated(course=course, group=group, actor_user=request.user)
        except Exception:
            pass

        return Response(_serialize_course_with_items(course))

    # DELETE — soft delete
    course.deleted_at = timezone.now()
    course.save(update_fields=['deleted_at'])
    return Response(status=204)


# ============================================================================
# Module endpoints (blank-page course surface, Slice 2)
# ============================================================================

MODULE_TEXT_FIELDS = ('title', 'summary', 'audience', 'span', 'content_pointer')


def _serialize_module(m):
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
        'content_pointer': m.content_pointer,
    }


def _apply_module_fields(module, data):
    """Copy the editable fields present in `data` onto `module`. Returns an error string or None."""
    for field in MODULE_TEXT_FIELDS:
        if field in data:
            value = data[field]
            setattr(module, field, (str(value).strip() if value is not None else None) or (
                '' if field == 'title' else None))
            if field == 'span':
                module.sync_span_parts()
    if 'expectations' in data:
        exp = data['expectations']
        if exp is None:
            module.expectations = None
        elif isinstance(exp, list):
            module.expectations = [str(e).strip() for e in exp if str(e).strip()] or None
        else:
            return 'expectations must be a list of strings'
    if 'effort_hours' in data:
        hours = data['effort_hours']
        if hours in (None, ''):
            module.effort_hours = None
        else:
            try:
                module.effort_hours = Decimal(str(hours))
            except InvalidOperation:
                return 'effort_hours must be a number'
    return None


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def list_or_create_modules(request, group_slug, course_slug):
    """GET/POST .../courses/{slug}/modules — the course's modules in order; POST adds one (title required)."""
    group, course = _course_for(group_slug, course_slug)
    live = Module.objects.filter(course=course, deleted_at__isnull=True).order_by('order_index', 'created_at')
    if request.method == 'GET':
        return Response([_serialize_module(m) for m in live])

    title = str(request.data.get('title') or '').strip()
    if not title:
        return Response({'detail': 'title is required'}, status=400)
    if live.filter(title__iexact=title).exists():
        return Response({'detail': f'This course already has a module titled "{title}".'}, status=400)
    module = Module(course=course, order_index=(live.aggregate(m=models.Max('order_index'))['m'] or 0) + 1)
    module.title = title
    err = _apply_module_fields(module, {k: v for k, v in request.data.items() if k != 'title'})
    if err:
        return Response({'detail': err}, status=400)
    module.save()
    return Response(_serialize_module(module), status=201)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def module_detail(request, group_slug, course_slug, module_id):
    """PATCH/DELETE .../courses/{slug}/modules/{id} — edit fields; DELETE soft-deletes."""
    group, course = _course_for(group_slug, course_slug)
    module = get_object_or_404(Module, id=module_id, course=course, deleted_at__isnull=True)
    if request.method == 'DELETE':
        module.deleted_at = timezone.now()
        module.save(update_fields=['deleted_at', 'updated_at'])
        return Response(status=204)
    if 'title' in request.data and not str(request.data['title'] or '').strip():
        return Response({'detail': 'title cannot be empty'}, status=400)
    err = _apply_module_fields(module, request.data)
    if err:
        return Response({'detail': err}, status=400)
    module.save()
    return Response(_serialize_module(module))


# ============================================================================
# Lesson endpoints
# ============================================================================

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def list_or_create_lessons(request, group_slug):
    """
    GET  /api/earthlab/{group_slug}/lessons — list lessons
    POST /api/earthlab/{group_slug}/lessons — create lesson
    """
    group, ct = _group_and_ct(group_slug)

    if request.method == 'GET':
        lessons = Lesson.objects.filter(
            sponsor_content_type=ct,
            sponsor_object_id=group.id,
            deleted_at__isnull=True,
        ).order_by('-updated_at')
        return Response([_serialize_lesson(l) for l in lessons])

    # POST — create
    module, err = _resolve_module(group, request.data.get('module_id'))
    if err:
        return Response({'error': err}, status=400)
    with transaction.atomic():
        lesson = Lesson(
            title=request.data.get('title', ''),
            summary=request.data.get('summary', ''),
            body=request.data.get('body', ''),
            status=request.data.get('status', 'draft'),
            difficulty_level=request.data.get('difficulty_level', ''),
            estimated_duration=request.data.get('estimated_duration'),
            tiptap_json=request.data.get('tiptap_json'),
            author=request.user,
            submitted_by=request.user,
            module=module,
            module_order=(request.data.get('module_order') or (_next_module_order(module) if module else 0)),
        )
        lesson.set_sponsor(group)
        lesson.save()

    # Fire activity producer (reuse course_updated — any earthlab change counts)
    try:
        from earthlab.producers import on_earthlab_course_updated
        on_earthlab_course_updated(course=lesson, group=group, actor_user=request.user)
    except Exception:
        pass

    return Response(_serialize_lesson(lesson), status=201)


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def lesson_detail(request, group_slug, lesson_slug):
    """
    GET    /api/earthlab/{group_slug}/lessons/{lesson_slug}
    PATCH  /api/earthlab/{group_slug}/lessons/{lesson_slug}
    DELETE /api/earthlab/{group_slug}/lessons/{lesson_slug}
    """
    group, ct = _group_and_ct(group_slug)
    lesson = get_object_or_404(
        Lesson,
        slug=lesson_slug,
        sponsor_content_type=ct,
        sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )

    if request.method == 'GET':
        return Response(_serialize_lesson(lesson))

    if request.method == 'PATCH':
        allowed = [
            'title', 'summary', 'body', 'status', 'difficulty_level',
            'estimated_duration', 'tiptap_json',
        ]
        if 'module_id' in request.data:
            module, err = _resolve_module(group, request.data.get('module_id'))
            if err:
                return Response({'error': err}, status=400)
        with transaction.atomic():
            for field in allowed:
                if field in request.data:
                    setattr(lesson, field, request.data[field])
            if 'module_id' in request.data:
                moved = (lesson.module_id != (module.id if module else None))
                lesson.module = module
                if module is None:
                    lesson.module_order = 0
                elif 'module_order' not in request.data and (moved or not lesson.module_order):
                    lesson.module_order = _next_module_order(module)
            if 'module_order' in request.data:
                lesson.module_order = request.data['module_order'] or 0
            lesson.save()
        return Response(_serialize_lesson(lesson))

    # DELETE — soft delete
    lesson.deleted_at = timezone.now()
    lesson.save(update_fields=['deleted_at'])
    return Response(status=204)


# ============================================================================
# Course Items (Outline)
# ============================================================================

CONTENT_TYPE_MAP = {
    'lesson': Lesson,
    'collection': Collection,
}


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def add_course_item(request, group_slug, course_slug):
    """POST /api/earthlab/{group_slug}/courses/{course_slug}/items"""
    group, ct = _group_and_ct(group_slug)
    course = get_object_or_404(
        Course, slug=course_slug,
        sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )

    content_type_label = request.data.get('content_type', '')
    content_id = request.data.get('content_id', '')
    model_class = CONTENT_TYPE_MAP.get(content_type_label)
    if not model_class:
        return Response({'error': 'Invalid content_type'}, status=400)

    content_obj = get_object_or_404(model_class, id=content_id, deleted_at__isnull=True)
    content_ct = ContentType.objects.get_for_model(model_class)

    with transaction.atomic():
        max_pos = CourseItem.objects.filter(course=course).aggregate(
            m=models.Max('position'))['m'] or 0
        item = CourseItem.objects.create(
            course=course,
            content_type=content_ct,
            content_object_id=content_obj.id,
            position=max_pos + 1,
            section_title=request.data.get('section_title', ''),
        )

    return Response({
        'id': str(item.id),
        'position': item.position,
        'section_title': item.section_title,
        'content_type': content_ct.model,
        'content_id': str(content_obj.id),
        'content_title': getattr(content_obj, 'title', ''),
        'content_slug': getattr(content_obj, 'slug', ''),
        'estimated_duration': getattr(content_obj, 'estimated_duration', None),
    }, status=201)


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def remove_course_item(request, group_slug, course_slug, item_id):
    """DELETE /api/earthlab/{group_slug}/courses/{course_slug}/items/{item_id}"""
    group, ct = _group_and_ct(group_slug)
    course = get_object_or_404(
        Course, slug=course_slug,
        sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )
    item = get_object_or_404(CourseItem, id=item_id, course=course)
    item.delete()
    return Response(status=204)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def reorder_course_items(request, group_slug, course_slug):
    """POST /api/earthlab/{group_slug}/courses/{course_slug}/items/reorder"""
    group, ct = _group_and_ct(group_slug)
    course = get_object_or_404(
        Course, slug=course_slug,
        sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )

    items_data = request.data.get('items', [])
    if not items_data:
        return Response({'error': 'items required'}, status=400)

    with transaction.atomic():
        # Clear positions first to avoid unique constraint violations
        CourseItem.objects.filter(course=course).update(position=0)
        for entry in items_data:
            CourseItem.objects.filter(
                id=entry['id'], course=course,
            ).update(position=entry['position'])

    return Response(status=204)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def list_available_content(request, group_slug):
    """GET /api/earthlab/{group_slug}/available-content"""
    group, ct = _group_and_ct(group_slug)

    lessons = Lesson.objects.filter(
        sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    ).order_by('title')

    collections = Collection.objects.filter(
        sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    ).order_by('title')

    return Response({
        'lessons': [
            {'id': str(l.id), 'title': l.title, 'slug': l.slug}
            for l in lessons
        ],
        'collections': [
            {'id': str(col.id), 'title': col.title, 'slug': col.slug,
             'scope': col.scope}
            for col in collections
        ],
    })


# ============================================================================
# Course Runs
# ============================================================================

def _is_steward(user, group):
    """Site staff, or an admin or steward of the Group (as earthlab/api/steward_views.py)."""
    if user.is_staff:
        return True
    membership = GroupService.get_user_membership(group, user)
    return bool(membership and (membership.is_admin() or membership.is_steward()))


_NOT_STEWARD = {'detail': 'Group admin or steward required.'}


def _serialize_cohort(cohort):
    forum = cohort_forum(cohort)
    return {
        'forum_slug': forum.slug if forum else None,
        'id': str(cohort.id),
        'title': cohort.title,
        'status': cohort.status,
        'enrollment_policy': cohort.enrollment_policy,
        'enrollment_eligibility': cohort.enrollment_eligibility,
        'effective_enrollment_eligibility': cohort.effective_eligibility(),
        'start_date': cohort.start_date,
        'end_date': cohort.end_date,
        'max_enrollment': cohort.max_enrollment,
        'enrollment_count': cohort.enrollments.filter(
            status__in=['enrolled', 'completed'],
        ).count(),
        'created_at': cohort.created_at,
    }


def _cohort_override(course, data):
    """(value, None) for a Cohort's own eligibility from request data, or (None, Response) when it is refused.

    Null or empty means inherit the Course. A value is accepted only when the Course allows overrides.
    """
    if 'enrollment_eligibility' not in data:
        return None, None
    value = data['enrollment_eligibility'] or None
    if value is None:
        return None, None
    if value not in _ELIGIBILITY_VALUES:
        return None, Response(_ELIGIBILITY_ERROR, status=400)
    if not course.cohorts_may_override:
        return None, Response({'error': 'This Course does not allow its Cohorts to override eligibility.'}, status=400)
    return value, None


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def list_or_create_cohorts(request, group_slug, course_slug):
    """
    GET  /api/earthlab/{group_slug}/courses/{course_slug}/cohorts
    POST /api/earthlab/{group_slug}/courses/{course_slug}/cohorts
    """
    group, ct = _group_and_ct(group_slug)
    course = get_object_or_404(
        Course, slug=course_slug,
        sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )

    if request.method == 'GET':
        cohorts = Cohort.objects.filter(
            course=course, deleted_at__isnull=True,
        ).order_by('-start_date', '-created_at')
        return Response([_serialize_cohort(r) for r in cohorts])

    # POST
    if not _is_steward(request.user, group):
        return Response(_NOT_STEWARD, status=403)
    override, error = _cohort_override(course, request.data)
    if error:
        return error
    with transaction.atomic():
        cohort = Cohort.objects.create(
            course=course,
            title=request.data.get('title', ''),
            status=request.data.get('status', 'upcoming'),
            enrollment_policy=request.data.get('enrollment_policy', 'open'),
            enrollment_eligibility=override,
            start_date=request.data.get('start_date'),
            end_date=request.data.get('end_date'),
            max_enrollment=request.data.get('max_enrollment'),
        )
        if request.data.get('with_forum') in (True, 'true', 'True', 1, '1'):
            create_cohort_forum(cohort, request.user)     # the instructor's opt-in to a Threadworks Forum
    return Response(_serialize_cohort(cohort), status=201)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def cohort_detail(request, group_slug, course_slug, cohort_id):
    """
    PATCH  /api/earthlab/{group_slug}/courses/{course_slug}/cohorts/{cohort_id}
    DELETE /api/earthlab/{group_slug}/courses/{course_slug}/cohorts/{cohort_id}
    """
    group, ct = _group_and_ct(group_slug)
    course = get_object_or_404(
        Course, slug=course_slug,
        sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )
    cohort = get_object_or_404(Cohort, id=cohort_id, course=course, deleted_at__isnull=True)
    if not _is_steward(request.user, group):
        return Response(_NOT_STEWARD, status=403)

    if request.method == 'PATCH':
        allowed = ['title', 'status', 'enrollment_policy', 'start_date', 'end_date', 'max_enrollment']
        override, error = _cohort_override(course, request.data)
        if error:
            return error
        with transaction.atomic():
            for field in allowed:
                if field in request.data:
                    setattr(cohort, field, request.data[field])
            if 'enrollment_eligibility' in request.data:
                cohort.enrollment_eligibility = override
            cohort.save()
        return Response(_serialize_cohort(cohort))

    # DELETE
    cohort.deleted_at = timezone.now()
    cohort.save(update_fields=['deleted_at'])
    return Response(status=204)


@api_view(['POST', 'DELETE'])
@permission_classes([IsAuthenticated])
def cohort_forum_opt_in(request, group_slug, course_slug, cohort_id):
    """
    POST   .../cohorts/{cohort_id}/forum  — attach the Cohort's Threadworks Forum (idempotent; reopens an archived one)
    DELETE .../cohorts/{cohort_id}/forum  — opt out: archive it (posts stay)
    """
    group, ct = _group_and_ct(group_slug)
    course = get_object_or_404(
        Course, slug=course_slug,
        sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )
    cohort = get_object_or_404(Cohort, id=cohort_id, course=course, deleted_at__isnull=True)
    if not _is_steward(request.user, group):
        return Response(_NOT_STEWARD, status=403)
    if request.method == 'DELETE':
        archive_cohort_forum(cohort)
        return Response(status=204)
    forum = create_cohort_forum(cohort, request.user)
    return Response({'forum_slug': forum.slug}, status=201)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def enroll_in_cohort(request, group_slug, course_slug, cohort_id):
    """POST /api/earthlab/{group_slug}/courses/{course_slug}/cohorts/{cohort_id}/enroll"""
    group, ct = _group_and_ct(group_slug)
    course = get_object_or_404(
        Course, slug=course_slug,
        sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )
    cohort = get_object_or_404(Cohort, id=cohort_id, course=course, deleted_at__isnull=True)

    if cohort.enrollment_policy == 'closed':
        return Response({'error': 'Enrollment is closed'}, status=400)
    if cohort.enrollment_policy == 'invite':
        return Response({'error': 'Enrollment is by invitation'}, status=400)
    if (cohort.effective_eligibility() == EnrollmentEligibility.GROUP_MEMBERS
            and not GroupService.get_user_membership(group, request.user)):
        return Response({'error': 'This course is open to members of the group only.'}, status=403)

    if cohort.max_enrollment:
        current = cohort.enrollments.filter(status__in=['enrolled', 'completed']).count()
        if current >= cohort.max_enrollment:
            return Response({'error': 'Cohort is full'}, status=400)

    enrollment, created = Enrollment.objects.get_or_create(
        cohort=cohort,
        user=request.user,
        defaults={'status': 'enrolled'},
    )

    if not created and enrollment.status == 'dropped':
        enrollment.status = 'enrolled'
        enrollment.save(update_fields=['status'])

    return Response({
        'id': str(enrollment.id),
        'status': enrollment.status,
        'enrolled_at': enrollment.enrolled_at,
    }, status=201 if created else 200)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_progress(request, group_slug, course_slug, cohort_id):
    """GET /api/earthlab/{group_slug}/courses/{course_slug}/cohorts/{cohort_id}/progress"""
    group, ct = _group_and_ct(group_slug)
    course = get_object_or_404(
        Course, slug=course_slug,
        sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )
    cohort = get_object_or_404(Cohort, id=cohort_id, course=course, deleted_at__isnull=True)
    enrollment = get_object_or_404(Enrollment, cohort=cohort, user=request.user)

    lesson_progress = LessonProgress.objects.filter(enrollment=enrollment)
    total_items = CourseItem.objects.filter(course=course).count()
    completed_lessons = lesson_progress.filter(status=ProgressStatus.COMPLETED).count()

    return Response({
        'enrollment_id': str(enrollment.id),
        'enrollment_status': enrollment.status,
        'total_items': total_items,
        'completed_lessons': completed_lessons,
        'lessons': [
            {
                'id': str(lp.id),
                'lesson_content_type': lp.lesson_content_type.model,
                'lesson_object_id': str(lp.lesson_object_id),
                'status': lp.status,
                'started_at': lp.started_at,
                'completed_at': lp.completed_at,
            }
            for lp in lesson_progress
        ],
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def mark_lesson_complete(request, group_slug, course_slug, cohort_id):
    """POST /api/earthlab/{group_slug}/courses/{course_slug}/cohorts/{cohort_id}/mark-complete"""
    group, ct = _group_and_ct(group_slug)
    course = get_object_or_404(
        Course, slug=course_slug,
        sponsor_content_type=ct, sponsor_object_id=group.id,
        deleted_at__isnull=True,
    )
    cohort = get_object_or_404(Cohort, id=cohort_id, course=course, deleted_at__isnull=True)
    enrollment = get_object_or_404(Enrollment, cohort=cohort, user=request.user)

    content_type_label = request.data.get('content_type', 'lesson')
    content_id = request.data.get('content_id', '')

    model_class = CONTENT_TYPE_MAP.get(content_type_label)
    if not model_class:
        return Response({'error': 'Invalid content_type'}, status=400)

    content_ct = ContentType.objects.get_for_model(model_class)

    progress, created = LessonProgress.objects.get_or_create(
        enrollment=enrollment,
        lesson_content_type=content_ct,
        lesson_object_id=content_id,
        defaults={
            'status': ProgressStatus.COMPLETED,
            'started_at': timezone.now(),
            'completed_at': timezone.now(),
        },
    )

    if not created and progress.status != ProgressStatus.COMPLETED:
        progress.status = ProgressStatus.COMPLETED
        progress.completed_at = timezone.now()
        progress.save(update_fields=['status', 'completed_at'])

    return Response({
        'id': str(progress.id),
        'status': progress.status,
        'completed_at': progress.completed_at,
    })
