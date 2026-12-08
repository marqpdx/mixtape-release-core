# Course participant experience, Slice 1: the learner's endpoints. Synthetic data only.
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from rest_framework.test import APIClient

from earthlab.choices import CourseStatus, EnrollmentStatus
from earthlab.models import Course, Cohort, Enrollment, Lesson, Module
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
        self.cohort = Cohort.objects.create(course=self.course, title="Cohort One")
        self.m1 = Module.objects.create(
            course=self.course, title="Recognize", order_index=0, summary="See the matter.",
            expectations=["Likely able to mark nouns"], content_pointer="zz/secret-canon.md §5")
        self.m2 = Module.objects.create(course=self.course, title="Shape", order_index=1)
        self.enrollment = Enrollment.objects.create(cohort=self.cohort, user=self.learner)
        self.client = APIClient()
        self.client.force_authenticate(self.learner)
        self.base = f"/api/earthlab/participant-group/courses/craft/cohorts/{self.cohort.id}"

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
        self.assertEqual(data["cohort"]["title"], "Cohort One")

    def test_learn_carries_the_cohort_forum_slug_only_when_opted_in(self):
        from threadworks.sponsor_access import create_cohort_forum
        self.assertIsNone(self.client.get(f"{self.base}/learn").json()["cohort"]["forum_slug"])
        forum = create_cohort_forum(self.cohort, self.steward)
        self.assertEqual(self.client.get(f"{self.base}/learn").json()["cohort"]["forum_slug"], forum.slug)

    def test_the_old_runs_paths_are_gone_after_the_cohort_rename(self):
        old = f"/api/earthlab/participant-group/courses/craft/runs/{self.cohort.id}/learn"
        self.assertEqual(self.client.get(old).status_code, 404)

    def test_course_reaches_its_cohorts_by_the_cohorts_related_name(self):
        self.assertEqual(list(self.course.cohorts.all()), [self.cohort])
        self.assertEqual(list(self.cohort.enrollments.all()), [self.enrollment])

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


class StewardEnrollmentTests(TestCase):
    """A steward adds and drops learners; nobody else can."""

    def setUp(self):
        from groups.models import GroupMembership
        User = get_user_model()
        self.steward = User.objects.create_user(username="s-steward", password="x")
        self.member = User.objects.create_user(username="s-member", password="x")
        self.other_member = User.objects.create_user(username="s-other", password="x")
        self.stranger = User.objects.create_user(username="s-stranger", password="x")
        self.group = GroupService.create_group(
            title="Steward Group", group_type=GroupType.COMMUNITY,
            created_by=self.steward, slug="steward-group")
        uct = ContentType.objects.get_for_model(User)
        for u in (self.member, self.other_member):
            GroupMembership.objects.create(
                group=self.group, member_content_type=uct, member_object_id=u.pk,
                roles=["member"], is_active=True, is_pending=False)
        gct = ContentType.objects.get_for_model(Group)
        self.course = Course.objects.create(
            title="Craft", slug="craft", status=CourseStatus.PUBLISHED,
            sponsor_content_type=gct, sponsor_object_id=self.group.id)
        self.cohort = Cohort.objects.create(course=self.course, title="Cohort One")
        Module.objects.create(course=self.course, title="Week 1", order_index=0)
        self.client = APIClient()
        self.client.force_authenticate(self.steward)
        self.url = f"/api/earthlab/steward-group/courses/craft/cohorts/{self.cohort.id}/enrollments"

    def test_steward_adds_lists_and_drops_a_member(self):
        r = self.client.post(self.url, {"username": "S-Member"}, format="json")  # case-insensitive
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["username"], "s-member")
        again = self.client.post(self.url, {"username": "s-member"}, format="json")
        self.assertEqual(again.status_code, 200)  # idempotent
        rows = self.client.get(self.url).json()
        self.assertEqual([x["username"] for x in rows], ["s-member"])
        self.assertEqual((rows[0]["modules_completed"], rows[0]["modules_total"]), (0, 1))
        dropped = self.client.delete(f"{self.url}/{rows[0]['id']}")
        self.assertEqual(dropped.json()["status"], "dropped")
        back = self.client.post(self.url, {"username": "s-member"}, format="json")
        self.assertEqual(back.status_code, 201)  # re-enrolled
        self.assertEqual(Enrollment.objects.filter(cohort=self.cohort).count(), 1)

    def test_the_enrolled_member_can_then_learn(self):
        self.client.post(self.url, {"username": "s-member"}, format="json")
        self.client.force_authenticate(self.member)
        r = self.client.get(f"/api/earthlab/steward-group/courses/craft/cohorts/{self.cohort.id}/learn")
        self.assertEqual(r.status_code, 200)

    def test_rejects_a_non_member_an_unknown_name_and_a_blank_name(self):
        self.assertEqual(self.client.post(self.url, {"username": "s-stranger"}, format="json").status_code, 400)
        self.assertEqual(self.client.post(self.url, {"username": "nobody"}, format="json").status_code, 404)
        self.assertEqual(self.client.post(self.url, {"username": " "}, format="json").status_code, 400)

    def test_a_plain_member_cannot_manage_enrolments(self):
        self.client.force_authenticate(self.member)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"username": "s-other"}, format="json").status_code, 403)


class ModuleLessonTests(TestCase):
    """Every lesson belongs to a module: authoring link, learner's week content, reader, progress, importer."""

    LESSONS_MD = (
        "## Lesson: The vision\nminutes: 15\nsummary: Start from the experience.\n\n"
        "Imagine a **captain's ready room**.\n\n### Dance backwards\n\n- capture\n- shape\n\n"
        "## Lesson: Four Seeds\nminutes: 20\n\nA restaurant day.\n"
    )

    def setUp(self):
        User = get_user_model()
        self.steward = User.objects.create_user(username="l-steward", password="x")
        self.learner = User.objects.create_user(username="l-learner", password="x")
        self.group = GroupService.create_group(
            title="Lesson Group", group_type=GroupType.COMMUNITY,
            created_by=self.steward, slug="lesson-group")
        gct = ContentType.objects.get_for_model(Group)
        self.course = Course.objects.create(
            title="Craft", slug="craft", status=CourseStatus.PUBLISHED,
            sponsor_content_type=gct, sponsor_object_id=self.group.id)
        self.cohort = Cohort.objects.create(course=self.course, title="Cohort One")
        self.m1 = Module.objects.create(course=self.course, title="Recognize — Dancing Backwards", order_index=1)
        self.m2 = Module.objects.create(course=self.course, title="Shape", order_index=2)
        Enrollment.objects.create(cohort=self.cohort, user=self.learner)
        self.api = APIClient()
        self.base = f"/api/earthlab/lesson-group/courses/craft/cohorts/{self.cohort.id}"

    def _import(self, **kw):
        import tempfile
        from django.core.management import call_command
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write(self.LESSONS_MD)
        call_command("import_module_lessons", "lesson-group", "craft", f.name,
                     module="recognize", user="l-steward", verbosity=0, **kw)

    def test_import_creates_ordered_published_lessons_and_is_idempotent(self):
        self._import()
        self._import()
        lessons = list(Lesson.objects.filter(module=self.m1).order_by("module_order"))
        self.assertEqual([l.title for l in lessons], ["The vision", "Four Seeds"])
        self.assertEqual([l.module_order for l in lessons], [1, 2])
        self.assertEqual(lessons[0].estimated_duration, 15)
        self.assertEqual(lessons[0].status, "published")
        self.assertEqual(lessons[0].tiptap_json["type"], "doc")
        self.assertEqual(Lesson.objects.filter(module=self.m1).count(), 2)

    def test_learner_sees_lessons_in_each_week_and_only_published(self):
        self._import()
        Lesson.objects.filter(title="Four Seeds").update(status="draft")
        self.api.force_authenticate(self.learner)
        weeks = self.api.get(f"{self.base}/learn").json()["modules"]
        self.assertEqual([l["title"] for l in weeks[0]["lessons"]], ["The vision"])
        self.assertEqual(weeks[1]["lessons"], [])

    def test_reader_returns_content_with_navigation_and_progress_roundtrips(self):
        self._import()
        self.api.force_authenticate(self.learner)
        first = Lesson.objects.get(title="The vision")
        data = self.api.get(f"{self.base}/lessons/{first.slug}").json()
        self.assertEqual(data["module"]["title"], "Recognize — Dancing Backwards")
        self.assertIsNone(data["previous"])
        self.assertEqual(data["next"]["title"], "Four Seeds")
        r = self.api.post(f"{self.base}/lessons/{first.slug}/progress", {"status": "completed"}, format="json")
        self.assertEqual(r.json()["status"], "completed")
        weeks = self.api.get(f"{self.base}/learn").json()["modules"]
        self.assertEqual(weeks[0]["lessons"][0]["status"], "completed")
        bad = self.api.post(f"{self.base}/lessons/{first.slug}/progress", {"status": "x"}, format="json")
        self.assertEqual(bad.status_code, 400)

    def test_reader_is_a_404_for_a_draft_lesson_and_for_a_non_learner(self):
        self._import()
        first = Lesson.objects.get(title="The vision")
        self.api.force_authenticate(self.learner)
        Lesson.objects.filter(pk=first.pk).update(status="draft")
        self.assertEqual(self.api.get(f"{self.base}/lessons/{first.slug}").status_code, 404)
        Lesson.objects.filter(pk=first.pk).update(status="published")
        self.api.force_authenticate(self.steward)  # not enrolled
        self.assertEqual(self.api.get(f"{self.base}/lessons/{first.slug}").status_code, 404)

    def test_authoring_api_links_a_lesson_to_a_module_of_the_same_group_only(self):
        self.api.force_authenticate(self.steward)
        url = "/api/earthlab/lesson-group/lessons"
        r = self.api.post(url, {"title": "Placed", "module_id": str(self.m1.id)}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual((r.json()["module_id"], r.json()["module_order"]), (str(self.m1.id), 1))
        r2 = self.api.post(url, {"title": "Second", "module_id": str(self.m1.id)}, format="json")
        self.assertEqual(r2.json()["module_order"], 2)
        # a module of some other group's course is refused
        other = GroupService.create_group(
            title="Other", group_type=GroupType.COMMUNITY, created_by=self.steward, slug="other-group")
        oc = Course.objects.create(
            title="Elsewhere", slug="elsewhere", sponsor_content_type=ContentType.objects.get_for_model(Group),
            sponsor_object_id=other.id)
        om = Module.objects.create(course=oc, title="Foreign", order_index=1)
        bad = self.api.post(url, {"title": "Nope", "module_id": str(om.id)}, format="json")
        self.assertEqual(bad.status_code, 400)
        # unlink via PATCH
        slug = r.json()["slug"]
        un = self.api.patch(f"{url}/{slug}", {"module_id": None}, format="json")
        self.assertEqual((un.json()["module_id"], un.json()["module_order"]), (None, 0))


class AdminSlugTests(TestCase):
    """slug is editable=False on BaseContent; the admin shows it only through readonly_fields."""

    def test_course_and_lesson_admin_show_the_slug(self):
        User = get_user_model()
        admin_user = User.objects.create_superuser(username="adm", email="adm@example.test", password="x")
        group = GroupService.create_group(
            title="Admin Group", group_type=GroupType.COMMUNITY, created_by=admin_user, slug="admin-group")
        gct = ContentType.objects.get_for_model(Group)
        course = Course.objects.create(
            title="Craft of Knowledge", status=CourseStatus.PUBLISHED,
            sponsor_content_type=gct, sponsor_object_id=group.id)
        lesson = Lesson(title="Dancing backwards", author=admin_user, submitted_by=admin_user)
        lesson.set_sponsor(group)
        lesson.save()
        self.assertEqual(course.slug, "craft-of-knowledge")
        self.client.force_login(admin_user)
        for model, obj in (("course", course), ("lesson", lesson)):
            change = self.client.get(f"/admin/earthlab/{model}/{obj.pk}/change/")
            self.assertEqual(change.status_code, 200)
            self.assertContains(change, obj.slug)
            self.assertContains(change, "field-slug")
            listing = self.client.get(f"/admin/earthlab/{model}/")
            self.assertContains(listing, obj.slug)


class StewardPreviewLearnTests(TestCase):
    """GET …/courses/{course}/preview/learn: the course as a learner sees it, for a steward; no enrolment, no progress."""

    def setUp(self):
        User = get_user_model()
        self.steward = User.objects.create_user(username="pv-steward", password="x")
        self.member = User.objects.create_user(username="pv-member", password="x")
        self.group = GroupService.create_group(
            title="Preview Group", group_type=GroupType.COMMUNITY,
            created_by=self.steward, slug="preview-group")
        gct = ContentType.objects.get_for_model(Group)
        # A DRAFT course: learners get a 404 for it, the steward's preview does not.
        self.course = Course.objects.create(
            title="Craft", slug="craft", summary="Four weeks.", status=CourseStatus.DRAFT,
            sponsor_content_type=gct, sponsor_object_id=self.group.id)
        self.m1 = Module.objects.create(course=self.course, title="Recognize", order_index=0, content_pointer="zz/secret.md")
        self.m2 = Module.objects.create(course=self.course, title="Shape", order_index=1)
        self.url = "/api/earthlab/preview-group/courses/craft/preview/learn"
        self.api = APIClient()

    def test_steward_sees_the_learner_shape_of_a_draft_course_without_progress(self):
        self.api.force_authenticate(self.steward)
        r = self.api.get(self.url)
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual([m["title"] for m in d["modules"]], ["Recognize", "Shape"])
        self.assertTrue(all(m["status"] == "not_started" for m in d["modules"]))
        self.assertNotIn("content_pointer", d["modules"][0])
        self.assertIsNone(d["enrollment"])
        self.assertIsNone(d["cohort"]["id"])
        self.assertEqual(d["next_module_id"], str(self.m1.id))
        self.assertEqual(d["preview"], {"course_status": CourseStatus.DRAFT, "hidden_lessons": 0})

    def test_preview_has_the_same_keys_as_the_learner_page(self):
        cohort = Cohort.objects.create(course=self.course, title="Cohort One")
        self.course.status = CourseStatus.PUBLISHED
        self.course.save()
        Enrollment.objects.create(cohort=cohort, user=self.member)
        self.api.force_authenticate(self.member)
        learner = self.api.get(f"/api/earthlab/preview-group/courses/craft/cohorts/{cohort.id}/learn").json()
        self.api.force_authenticate(self.steward)
        preview = self.api.get(self.url).json()
        self.assertEqual(set(preview) - {"preview"}, set(learner))
        self.assertEqual(set(preview["modules"][0]), set(learner["modules"][0]))

    def test_a_plain_member_and_an_anonymous_caller_cannot_preview(self):
        self.api.force_authenticate(self.member)
        self.assertEqual(self.api.get(self.url).status_code, 404)
        self.api.force_authenticate(None)
        self.assertIn(self.api.get(self.url).status_code, (401, 403))

    def test_unknown_course_is_a_404_for_the_steward(self):
        self.api.force_authenticate(self.steward)
        self.assertEqual(self.api.get("/api/earthlab/preview-group/courses/nope/preview/learn").status_code, 404)
