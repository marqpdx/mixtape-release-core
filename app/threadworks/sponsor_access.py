# threadworks/sponsor_access.py
"""
Access to Forums that a Cohort sponsors (zz/addendum-cohorts-circles.md, Session Zero item 8).

A Cohort Forum is private to its Cohort. Enrollment is the only membership: learners whose
Enrollment is `enrolled` or `completed` (alumni keep access), plus the Group admins and
stewards of the Course's sponsoring Group, plus site staff. A dropped or waitlisted learner has no
access, and the posts they made stay. Everyone else gets a 404, so the Forum's existence is not
revealed. Forums with any other sponsor are untouched.
"""

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.utils.text import slugify

from .models import Forum

# Statuses that keep a learner in the Forum. Alumni (completed) stay; dropped and waitlisted do not.
_ACCESS_STATUSES = ("enrolled", "completed")


def _cohort_ct():
    from earthlab.models import Cohort
    return ContentType.objects.get_for_model(Cohort)


def cohort_of(forum):
    """The Cohort that sponsors this Forum, or None when another kind of sponsor does."""
    if forum.sponsor_content_type_id != _cohort_ct().id:
        return None
    return forum.sponsor


def is_cohort_staff(user, cohort):
    """Site staff, or an admin or steward of the Group that sponsors the Cohort's Course."""
    if not user or not user.is_authenticated:
        return False
    if user.is_staff or user.is_superuser:
        return True
    from groups.models import Group
    from groups.services.groups import GroupService
    course = cohort.course
    if course.sponsor_content_type_id != ContentType.objects.get_for_model(Group).id:
        return False
    membership = GroupService.get_user_membership(course.sponsor, user)
    return bool(membership and (membership.is_admin() or membership.is_steward()))


def can_view_cohort_forum(user, forum):
    cohort = cohort_of(forum)
    if cohort is None:
        return True
    if not user or not user.is_authenticated:
        return False
    from earthlab.models import Enrollment
    if Enrollment.objects.filter(cohort=cohort, user=user, status__in=_ACCESS_STATUSES).exists():
        return True
    return is_cohort_staff(user, cohort)


def forum_for_request(request, forum_slug):
    """The live Forum for a slug, or Http404 when it is a Cohort Forum the user may not see."""
    forum = Forum.objects.filter(slug=forum_slug, is_archived=False).first()
    if forum is None or not can_view_cohort_forum(request.user, forum):
        raise Http404("No Forum matches the given query.")
    return forum


def create_cohort_forum(cohort, created_by):
    """The Cohort's Forum, created once (idempotent). Cohort staff only; private to the Cohort."""
    if not is_cohort_staff(created_by, cohort):
        raise PermissionDenied("Only Group admins and stewards may create a Cohort Forum.")
    existing = Forum.objects.filter(sponsor_content_type=_cohort_ct(), sponsor_object_id=cohort.pk).first()
    if existing:
        return existing
    course = cohort.course
    label = cohort.title or "Cohort"
    forum = Forum(
        title=f"{course.title} — {label}",
        slug=f"{slugify(course.slug)[:60]}-{str(cohort.pk)[:8]}",   # the Cohort id keeps slugs unique across sponsors
        visibility="group",
        submitted_by=created_by,
    )
    forum.set_sponsor(cohort)
    forum.save()
    return forum
