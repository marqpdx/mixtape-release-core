# Course participant experience, Slice 1: the learner's endpoints. Synthetic data only.
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from rest_framework.test import APIClient

from earthlab.choices import CourseStatus, EnrollmentStatus
from earthlab.models import Course, CourseRun, Enrollment, Module
from groups.models import Group
from groups.models.dec_enums import GroupType
from groups.services.groups import GroupService


class ParticipantApiTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.steward = User.objects.create_user(username="p-steward", password="x")
        self.learner = User.objects.create_user(username="p-learner", password="x")
        self.outsider = User.objects.create_user(username="p-outsider", password="x")
        self.group = GroupService.create_group(
            title="Participant Group", group_type=GroupType.COMMUNITY,
            created_by=self.steward, slug="participant-group")
        gct = ContentType.objects.get_for_model(Group)
        self.course = Course.objects.create(
            title="Craft of Knowledge", slug="craft", summary="Four weeks.",
            status=CourseStatus.PUBLISHED, sponsor_content_type=gct, sponsor_object_id=self.group.id)
        self.run = CourseRun.objects.create(course=self.course, title="Cohort One")
        self.m1 = Module.objects.create(
            course=self.course, title="Recognize", order_index=0, summary="See the matter.",
            expectations=["Likely able to mark nouns"], content_pointer="zz/secret-canon.md §5")
        self.m2 = Module.objects.create(course=self.course, title="Shape", order_index=1)
        self.enrollment = Enrollment.objects.create(course_run=self.run, user=self.learner)
        self.client = APIClient()
        self.client.force_authenticate(self.learner)
        self.base = f"/api/earthlab/participant-group/courses/craft/runs/{self.run.id}"

    def test_my_enrollments_lists_only_the_callers_published_courses(self):
        r = self.client.get("/api/earthlab/me/enrollments")
        self.assertEqual(r.status_code, 200)
        rows = r.json()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["course"]["title"], "Craft of Knowledge")
        self.assertEqual(rows[0]["group"]["slug"], "participant-group")
        self.assertEqual((rows[0]["modules_total"], rows[0]["modules_completed"]), (2, 0))
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.get("/api/earthlab/me/enrollments").json(), [])

    def test_learn_returns_weeks_in_order_without_the_authoring_pointer(self):
        data = self.client.get(f"{self.base}/learn").json()
        self.assertEqual([m["title"] for m in data["modules"]], ["Recognize", "Shape"])
        self.assertNotIn("content_pointer", data["modules"][0])
        self.assertEqual(data["next_module_id"], str(self.m1.id))
        self.assertEqual(data["run"]["title"], "Cohort One")

    def test_learn_is_a_404_for_a_member_who_is_not_enrolled(self):
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.get(f"{self.base}/learn").status_code, 404)

    def test_learn_is_a_404_for_a_dropped_learner_and_for_a_draft_course(self):
        self.enrollment.status = EnrollmentStatus.DROPPED
        self.enrollment.save()
        self.assertEqual(self.client.get(f"{self.base}/learn").status_code, 404)
        self.enrollment.status = EnrollmentStatus.ENROLLED
        self.enrollment.save()
        self.course.status = CourseStatus.DRAFT
        self.course.save()
        self.assertEqual(self.client.get(f"{self.base}/learn").status_code, 404)
        self.assertEqual(self.client.get("/api/earthlab/me/enrollments").json(), [])

    def test_alumnus_keeps_reading(self):
        self.enrollment.status = EnrollmentStatus.COMPLETED
        self.enrollment.save()
        self.assertEqual(self.client.get(f"{self.base}/learn").status_code, 200)

    def test_progress_rolls_up_and_can_be_reopened(self):
        url = f"{self.base}/modules/{self.m1.id}/progress"
        r = self.client.post(url, {"status": "completed"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json()["modules_total"], r.json()["modules_completed"]), (2, 1))
        learn = self.client.get(f"{self.base}/learn").json()
        self.assertEqual(learn["next_module_id"], str(self.m2.id))
        self.assertEqual(learn["modules"][0]["status"], "completed")
        r = self.client.post(url, {"status": "not_started"}, format="json")
        self.assertEqual(r.json()["modules_completed"], 0)
        self.assertIsNone(r.json()["completed_at"])

    def test_progress_rejects_bad_status_and_other_peoples_enrolment(self):
        url = f"{self.base}/modules/{self.m1.id}/progress"
        self.assertEqual(self.client.post(url, {"status": "bogus"}, format="json").status_code, 400)
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.post(url, {"status": "completed"}, format="json").status_code, 404)
