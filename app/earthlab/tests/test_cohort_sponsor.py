# Cohort.sponsor: the Group that sponsored the Cohort at the time it ran (addendum zz/addendum-cohorts-circles.md, §3).
from django.contrib.contenttypes.models import ContentType

from earthlab.models import Cohort, Course
from earthlab.tests.test_course_surface_api import _SurfaceBase
from groups.models import Group
from groups.models.dec_enums import GroupType
from groups.services.groups import GroupService


class CohortSponsorTests(_SurfaceBase):
    def _course(self):
        course = Course(title="Craft", slug="craft", status="draft", author=self.user, submitted_by=self.user)
        course.set_sponsor(self.group)
        course.save()
        return course

    def test_a_new_cohort_records_the_courses_sponsor(self):
        cohort = Cohort.objects.create(course=self._course())
        self.assertEqual(cohort.sponsor_content_type, ContentType.objects.get_for_model(Group))
        self.assertEqual(str(cohort.sponsor_object_id), str(self.group.pk))
        self.assertEqual(cohort.sponsor, self.group)

    def test_created_through_the_api_records_it_too(self):
        self._course()
        r = self.client.post("/api/earthlab/surface-group/courses/craft/cohorts", {"title": "Jan"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(Cohort.objects.get().sponsor, self.group)

    def test_a_course_transfer_leaves_past_cohorts_with_the_old_group(self):
        course = self._course()
        past = Cohort.objects.create(course=course, title="Ran under A")
        group_b = GroupService.create_group(
            title="Group B", group_type=GroupType.COMMUNITY, created_by=self.user, slug="group-b")
        course.set_sponsor(group_b)
        course.save()
        future = Cohort.objects.create(course=course, title="Runs under B")
        past.refresh_from_db()
        self.assertEqual(past.sponsor, self.group)       # lineage kept, not rewritten
        self.assertEqual(future.sponsor, group_b)

    def test_an_explicit_sponsor_is_not_overwritten_on_later_saves(self):
        course = self._course()
        cohort = Cohort.objects.create(course=course)
        group_b = GroupService.create_group(
            title="Group B", group_type=GroupType.COMMUNITY, created_by=self.user, slug="group-b")
        course.set_sponsor(group_b)
        course.save()
        cohort.title = "renamed"
        cohort.save()
        cohort.refresh_from_db()
        self.assertEqual(cohort.sponsor, self.group)
