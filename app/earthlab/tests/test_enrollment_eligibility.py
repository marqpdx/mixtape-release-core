# Who may enrol (eligibility, on the Course; a Cohort may override when the Course allows it)
# and how (the Cohort's door: open allows self-enrol; invite and closed do not; a steward can always add).
# CTO, 2026-12-07. Synthetic data only.
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from rest_framework.test import APIClient

from earthlab.models import Cohort, Course, Enrollment
from earthlab.tests.test_course_surface_api import _SurfaceBase
from groups.models import GroupMembership

User = get_user_model()


class EnrollmentEligibilityTests(_SurfaceBase):
    def setUp(self):
        super().setUp()  # self.user is the Group's admin
        self.course = Course(title="Craft", slug="craft", status="published", author=self.user, submitted_by=self.user)
        self.course.set_sponsor(self.group)
        self.course.save()
        self.cohort = Cohort.objects.create(course=self.course, title="Jan")
        self.member = User.objects.create_user(username="insider", password="x")
        GroupMembership.objects.create(
            group=self.group, member_content_type=ContentType.objects.get_for_model(User),
            member_object_id=self.member.pk, roles=["member"], is_active=True, is_pending=False)
        self.outsider = User.objects.create_user(username="outsider", password="x")
        self.cohorts_url = "/api/earthlab/surface-group/courses/craft/cohorts"
        self.enroll_url = f"{self.cohorts_url}/{self.cohort.id}/enroll"
        self.add_url = f"{self.cohorts_url}/{self.cohort.id}/enrollments"

    def _as(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def _course(self, **fields):
        for k, v in fields.items():
            setattr(self.course, k, v)
        self.course.save()

    # --- the model ---------------------------------------------------------------

    def test_a_course_is_group_only_and_closed_to_overrides_by_default(self):
        self.assertEqual(self.course.enrollment_eligibility, "group_members")
        self.assertFalse(self.course.cohorts_may_override)
        self.assertIsNone(self.cohort.enrollment_eligibility)
        self.assertEqual(self.cohort.effective_eligibility(), "group_members")

    def test_a_cohort_value_counts_only_when_the_course_allows_override(self):
        self.cohort.enrollment_eligibility = "any_member"
        self.cohort.save()
        self.assertEqual(self.cohort.effective_eligibility(), "group_members")  # override is off
        self._course(cohorts_may_override=True)
        self.cohort.refresh_from_db()
        self.assertEqual(self.cohort.effective_eligibility(), "any_member")
        self._course(enrollment_eligibility="any_member")
        self.cohort.enrollment_eligibility = "group_members"  # may be more private as well as less
        self.cohort.save()
        self.assertEqual(self.cohort.effective_eligibility(), "group_members")

    def test_a_cohort_with_no_value_inherits_the_course(self):
        self._course(enrollment_eligibility="any_member", cohorts_may_override=True)
        self.assertEqual(self.cohort.effective_eligibility(), "any_member")

    # --- self-enrol ----------------------------------------------------------------

    def test_self_enrol_needs_group_membership_by_default(self):
        self.assertEqual(self._as(self.outsider).post(self.enroll_url).status_code, 403)
        self.assertFalse(Enrollment.objects.filter(user=self.outsider).exists())
        self.assertEqual(self._as(self.member).post(self.enroll_url).status_code, 201)

    def test_self_enrol_for_any_member_when_the_course_says_so(self):
        self._course(enrollment_eligibility="any_member")
        self.assertEqual(self._as(self.outsider).post(self.enroll_url).status_code, 201)
        self.assertTrue(Enrollment.objects.filter(user=self.outsider, cohort=self.cohort).exists())

    def test_invite_and_closed_cohorts_refuse_self_enrol(self):
        for policy in ("invite", "closed"):
            self.cohort.enrollment_policy = policy
            self.cohort.save()
            self.assertEqual(self._as(self.member).post(self.enroll_url).status_code, 400, policy)
        self.assertFalse(Enrollment.objects.exists())

    def test_a_cohort_override_opens_one_cohort_of_a_group_only_course(self):
        self._course(cohorts_may_override=True)
        self.cohort.enrollment_eligibility = "any_member"
        self.cohort.save()
        self.assertEqual(self._as(self.outsider).post(self.enroll_url).status_code, 201)
        other = Cohort.objects.create(course=self.course, title="In-house")
        self.assertEqual(self._as(self.outsider).post(f"{self.cohorts_url}/{other.id}/enroll").status_code, 403)

    # --- the steward adds ------------------------------------------------------------

    def test_the_steward_can_add_a_group_member_even_when_the_door_is_invite_only(self):
        self.cohort.enrollment_policy = "invite"
        self.cohort.save()
        r = self._as(self.user).post(self.add_url, {"username": "insider"}, format="json")
        self.assertEqual(r.status_code, 201)

    def test_the_steward_cannot_add_a_non_member_to_a_group_only_cohort(self):
        r = self._as(self.user).post(self.add_url, {"username": "outsider"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Enrollment.objects.filter(user=self.outsider).exists())

    def test_the_steward_can_add_a_non_member_when_any_member_is_eligible(self):
        self._course(enrollment_eligibility="any_member")
        r = self._as(self.user).post(self.add_url, {"username": "outsider"}, format="json")
        self.assertEqual(r.status_code, 201)

    # --- the API fields ---------------------------------------------------------------

    def test_course_create_and_patch_carry_the_two_fields(self):
        made = self._make("Open Course", enrollment_eligibility="any_member", cohorts_may_override=True)
        self.assertEqual((made["enrollment_eligibility"], made["cohorts_may_override"]), ("any_member", True))
        r = self.client.patch(f"{self.base}/{made['slug']}", {"cohorts_may_override": False}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["cohorts_may_override"])

    def test_course_default_is_group_members_in_the_payload(self):
        made = self._make("Plain Course")
        self.assertEqual((made["enrollment_eligibility"], made["cohorts_may_override"]), ("group_members", False))

    def test_an_unknown_eligibility_is_refused(self):
        r = self.client.patch(f"{self.base}/craft", {"enrollment_eligibility": "everyone"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.course.refresh_from_db()
        self.assertEqual(self.course.enrollment_eligibility, "group_members")

    def test_a_cohort_may_set_eligibility_only_when_the_course_allows_it(self):
        url = f"{self.cohorts_url}/{self.cohort.id}"
        r = self._as(self.user).patch(url, {"enrollment_eligibility": "any_member"}, format="json")
        self.assertEqual(r.status_code, 400)
        self._course(cohorts_may_override=True)
        r = self._as(self.user).patch(url, {"enrollment_eligibility": "any_member"}, format="json")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual((body["enrollment_eligibility"], body["effective_enrollment_eligibility"]),
                         ("any_member", "any_member"))
        r = self._as(self.user).patch(url, {"enrollment_eligibility": None}, format="json")  # back to inherit
        self.assertEqual(r.json()["enrollment_eligibility"], None)
        self.assertEqual(r.json()["effective_enrollment_eligibility"], "group_members")

    def test_a_cohort_can_be_created_with_an_override(self):
        self._course(cohorts_may_override=True)
        r = self._as(self.user).post(
            self.cohorts_url, {"title": "Public", "enrollment_eligibility": "any_member"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["effective_enrollment_eligibility"], "any_member")

    def test_overriding_a_course_that_does_not_allow_it_leaves_no_cohort_behind(self):
        before = Cohort.objects.count()
        r = self._as(self.user).post(
            self.cohorts_url, {"title": "Public", "enrollment_eligibility": "any_member"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Cohort.objects.count(), before)
