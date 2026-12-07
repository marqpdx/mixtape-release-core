# Cohort create/edit/delete are steward-only, and a steward may opt a Cohort in to a Threadworks Forum.
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from rest_framework.test import APIClient

from earthlab.models import Cohort, Course
from earthlab.tests.test_course_surface_api import _SurfaceBase
from groups.models import GroupMembership
from threadworks.models import Forum

User = get_user_model()


class CohortEndpointTests(_SurfaceBase):
    def setUp(self):
        super().setUp()  # self.user is the Group's admin
        course = Course(title="Craft", slug="craft", status="draft", author=self.user, submitted_by=self.user)
        course.set_sponsor(self.group)
        course.save()
        self.course = course
        self.url = f"/api/earthlab/surface-group/courses/craft/cohorts"
        self.outsider = User.objects.create_user(username="outsider", password="x")
        self.member = User.objects.create_user(username="plain", password="x")
        GroupMembership.objects.create(
            group=self.group, member_content_type=ContentType.objects.get_for_model(User),
            member_object_id=self.member.pk, roles=["member"], is_active=True, is_pending=False)

    def _as(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def test_create_requires_a_steward(self):
        for who in (self.outsider, self.member):
            self.assertEqual(self._as(who).post(self.url, {"title": "X"}, format="json").status_code, 403)
        self.assertEqual(Cohort.objects.count(), 0)
        self.assertEqual(self._as(self.user).post(self.url, {"title": "Jan"}, format="json").status_code, 201)

    def test_edit_and_delete_require_a_steward(self):
        cohort = Cohort.objects.create(course=self.course, title="Jan")
        url = f"{self.url}/{cohort.id}"
        for who in (self.outsider, self.member):
            self.assertEqual(self._as(who).patch(url, {"title": "Hacked"}, format="json").status_code, 403)
            self.assertEqual(self._as(who).delete(url).status_code, 403)
        cohort.refresh_from_db()
        self.assertEqual((cohort.title, cohort.deleted_at), ("Jan", None))
        self.assertEqual(self._as(self.user).patch(url, {"title": "Feb"}, format="json").status_code, 200)

    def test_create_without_opt_in_has_no_forum(self):
        r = self._as(self.user).post(self.url, {"title": "Jan"}, format="json").json()
        self.assertIsNone(r["forum_slug"])
        self.assertEqual(Forum.objects.filter(slug__contains=r["id"][:8]).count(), 0)

    def test_create_with_forum_attaches_one(self):
        r = self._as(self.user).post(self.url, {"title": "Jan", "with_forum": True}, format="json").json()
        self.assertTrue(r["forum_slug"])
        self.assertIn(r["id"][:8], r["forum_slug"])
        self.assertEqual(Forum.objects.filter(slug=r["forum_slug"]).count(), 1)

    def test_opt_in_later_then_out_then_in_again(self):
        cohort = Cohort.objects.create(course=self.course, title="Jan")
        url = f"{self.url}/{cohort.id}/forum"
        steward = self._as(self.user)
        self.assertEqual(self._as(self.member).post(url).status_code, 403)
        first = steward.post(url)
        self.assertEqual(first.status_code, 201)
        slug = first.json()["forum_slug"]
        self.assertEqual(steward.post(url).json()["forum_slug"], slug)            # idempotent
        self.assertEqual(self._as(self.member).delete(url).status_code, 403)
        self.assertEqual(steward.delete(url).status_code, 204)                     # opt out archives
        self.assertTrue(Forum.objects.get(slug=slug).is_archived)
        listed = steward.get(self.url).json()
        self.assertIsNone([c for c in listed if c["id"] == str(cohort.id)][0]["forum_slug"])
        self.assertEqual(steward.post(url).json()["forum_slug"], slug)             # opt back in: same Forum
        self.assertFalse(Forum.objects.get(slug=slug).is_archived)
        self.assertEqual(Forum.objects.filter(slug=slug).count(), 1)
