# A Forum sponsored by a Cohort is private to that Cohort: enrolled learners and the Course's Group
# stewards and admins only (addendum zz/addendum-cohorts-circles.md; recon item 8). Group forums are unchanged.
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from rest_framework.test import APIClient

from earthlab.choices import EnrollmentStatus
from earthlab.models import Cohort, Course, Enrollment
from earthlab.tests.test_course_surface_api import _SurfaceBase
from groups.models import Group
from threadworks.models import Discussion, FeedPost, Forum, Post
from threadworks.sponsor_access import can_view_cohort_forum, create_cohort_forum

User = get_user_model()


class _CohortForumBase(_SurfaceBase):
    def setUp(self):
        super().setUp()  # self.user is the Group's creator (admin); self.group is the sponsor Group
        course = Course(title="Course One", slug="course-one", status="draft",
                        author=self.user, submitted_by=self.user)
        course.set_sponsor(self.group)
        course.save()
        self.cohort = Cohort.objects.create(course=course, title="January")
        self.learner = User.objects.create_user(username="learner", password="x")
        self.dropped = User.objects.create_user(username="dropped", password="x")
        self.outsider = User.objects.create_user(username="outsider", password="x")
        Enrollment.objects.create(cohort=self.cohort, user=self.learner)
        Enrollment.objects.create(cohort=self.cohort, user=self.dropped, status=EnrollmentStatus.DROPPED)
        self.forum = create_cohort_forum(self.cohort, self.user)
        self.slug = self.forum.slug
        d = Discussion.objects.create(forum=self.forum, title="Hello", created_by=self.learner)
        Post.objects.create(discussion=d, author=self.learner, content="First post")
        self.discussion = d

    def _client(self, user=None):
        c = APIClient()
        if user:
            c.force_authenticate(user)
        return c

    def _statuses(self, user):
        c = self._client(user)
        base = f"/api/threadworks/{self.slug}"
        return [c.get(base).status_code, c.get(f"{base}/discussions").status_code,
                c.get(f"{base}/discussions/{self.discussion.slug}").status_code,
                c.get(f"{base}/feed").status_code]


class CohortForumAccessTests(_CohortForumBase):
    def test_enrolled_learner_can_read(self):
        self.assertEqual(self._statuses(self.learner), [200, 200, 200, 200])

    def test_group_admin_can_read_without_enrolling(self):
        self.assertEqual(self._statuses(self.user), [200, 200, 200, 200])

    def test_group_steward_can_read(self):
        from groups.models import GroupMembership
        steward = User.objects.create_user(username="steward", password="x")
        GroupMembership.objects.create(
            group=self.group, member_content_type=ContentType.objects.get_for_model(User),
            member_object_id=steward.pk, roles=["member", "steward"], is_active=True, is_pending=False)
        self.assertEqual(self._statuses(steward), [200, 200, 200, 200])

    def test_plain_group_member_who_is_not_enrolled_gets_404(self):
        from groups.models import GroupMembership
        member = User.objects.create_user(username="plainmember", password="x")
        GroupMembership.objects.create(
            group=self.group, member_content_type=ContentType.objects.get_for_model(User),
            member_object_id=member.pk, roles=["member"], is_active=True, is_pending=False)
        self.assertEqual(self._statuses(member), [404, 404, 404, 404])

    def test_outsider_dropped_and_anonymous_get_404_everywhere(self):
        for who in (self.outsider, self.dropped, None):
            self.assertEqual(self._statuses(who), [404, 404, 404, 404], who)

    def test_outsider_cannot_post_but_learner_can(self):
        url = f"/api/threadworks/{self.slug}/discussions"
        body = {"title": "Q", "content": "A question"}
        self.assertEqual(self._client(self.outsider).post(url, body, format="json").status_code, 404)
        self.assertEqual(self._client(self.dropped).post(url, body, format="json").status_code, 404)
        self.assertEqual(self._client(self.learner).post(url, body, format="json").status_code, 201)

    def test_withdrawal_ends_access_but_keeps_posts(self):
        Enrollment.objects.filter(user=self.learner).update(status=EnrollmentStatus.DROPPED)
        self.assertEqual(self._statuses(self.learner), [404, 404, 404, 404])
        self.assertEqual(Post.objects.filter(author=self.learner).count(), 1)

    def test_completed_enrollment_keeps_access_for_alumni(self):
        Enrollment.objects.filter(user=self.learner).update(status=EnrollmentStatus.COMPLETED)
        self.assertEqual(self._statuses(self.learner), [200, 200, 200, 200])

    def test_activity_page_does_not_leak_cohort_forum_posts(self):
        r = self._client(self.outsider).get(f"/api/threadworks/users/{self.learner.id}/activity")
        if r.status_code == 404:
            self.skipTest("activity route differs")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["recent_discussions"], [])
        self.assertEqual(r.json()["recent_posts"], [])

    def test_course_sponsored_forum_is_staff_only_until_its_rule_is_written(self):
        course = self.cohort.course
        cf = Forum(title="Course Forum", slug="course-forum", visibility="public", submitted_by=self.user)
        cf.set_sponsor(course)
        cf.save()
        url = "/api/threadworks/course-forum"
        self.assertEqual(self._client(self.user).get(url).status_code, 200)       # group admin
        self.assertEqual(self._client(self.learner).get(url).status_code, 404)    # enrolled is not enough
        self.assertEqual(self._client(self.outsider).get(url).status_code, 404)
        self.assertEqual(self._client(None).get(url).status_code, 404)

    def test_group_forum_is_unchanged(self):
        gf = Forum(title="Open", slug="open-forum", visibility="public", submitted_by=self.user)
        gf.set_sponsor(self.group)
        gf.save()
        self.assertEqual(self._client(None).get("/api/threadworks/open-forum").status_code, 200)
        self.assertEqual(self._client(self.outsider).get("/api/threadworks/open-forum").status_code, 200)


class CohortForumStackroomTests(_CohortForumBase):
    """A Cohort Forum's posts are not ingested into any library (zz/spike-group-knowledge-corpus.md)."""

    def _ingest(self, discussion, **kw):
        from unittest import mock
        from inkwell import stackroom_integration_service as svc
        with mock.patch.object(svc, "ingest_text", return_value={"hash_sha256": "h"}) as ingest, \
             mock.patch("inkwell.stackroom_adapters.threadworks_discussion.get_or_create_group_library",
                        return_value="00000000-0000-0000-0000-000000000001"):
            svc.ingest_object(discussion, reason="test", **kw)
        return ingest

    def test_cohort_forum_discussion_is_not_ingested_even_when_forced(self):
        self.assertFalse(self._ingest(self.discussion).called)
        self.assertFalse(self._ingest(self.discussion, force=True).called)

    def test_group_forum_discussion_is_still_ingested(self):
        gf = Forum(title="Open", slug="open-forum-s", visibility="public", submitted_by=self.user)
        gf.set_sponsor(self.group)
        gf.save()
        d = Discussion.objects.create(forum=gf, title="Hi", created_by=self.user)
        Post.objects.create(discussion=d, author=self.user, content="hello")
        self.assertTrue(self._ingest(d).called)


    def test_group_forum_limited_to_specific_members_is_not_ingested(self):
        gf = Forum(title="Few", slug="few-forum", visibility="group", audience_type="subset", submitted_by=self.user)
        gf.set_sponsor(self.group)
        gf.save()
        d = Discussion.objects.create(forum=gf, title="Private", created_by=self.user)
        Post.objects.create(discussion=d, author=self.user, content="only some of us")
        self.assertFalse(self._ingest(d).called)
        self.assertFalse(self._ingest(d, force=True).called)

    def test_contained_circle_forum_is_not_ingested(self):
        gf = Forum(title="Circle", slug="circle-forum", visibility="group", is_contained_circle=True,
                   submitted_by=self.user)
        gf.set_sponsor(self.group)
        gf.save()
        d = Discussion.objects.create(forum=gf, title="Inside", created_by=self.user)
        Post.objects.create(discussion=d, author=self.user, content="circle only")
        self.assertFalse(self._ingest(d, force=True).called)


class FeedPostIngestTests(_CohortForumBase):
    """FeedPosts are deliberately not enqueued: no adapter, so each save used to fail three times."""

    def test_feed_post_and_its_posts_enqueue_nothing(self):
        from unittest import mock
        gf = Forum(title="Feed", slug="feed-forum", visibility="public", submitted_by=self.user)
        gf.set_sponsor(self.group)
        gf.save()
        with mock.patch("inkwell.stackroom_enqueue.enqueue_stackroom_ingest") as ing, \
             mock.patch("inkwell.stackroom_enqueue.enqueue_stackroom_deactivate") as deact:
            fp = FeedPost.objects.create(forum=gf, author=self.user, kind="text", body_text="hi")
            Post.objects.create(feed_post=fp, author=self.user, content="reply")
            fp.is_deleted = True
            fp.save()
        self.assertFalse(ing.called)
        self.assertFalse(deact.called)

    def test_a_discussion_post_still_enqueues_its_discussion(self):
        from unittest import mock
        with mock.patch("inkwell.stackroom_enqueue.enqueue_stackroom_ingest") as ing:
            Post.objects.create(discussion=self.discussion, author=self.learner, content="more")
        reasons = [c.kwargs.get("reason") for c in ing.call_args_list]
        self.assertIn("post_save", reasons)


class CreateCohortForumTests(_SurfaceBase):
    def setUp(self):
        super().setUp()
        course = Course(title="C", slug="c", status="draft", author=self.user, submitted_by=self.user)
        course.set_sponsor(self.group)
        course.save()
        self.cohort = Cohort.objects.create(course=course)

    def test_creates_one_private_forum_sponsored_by_the_cohort(self):
        f = create_cohort_forum(self.cohort, self.user)
        self.assertEqual(f.sponsor_content_type, ContentType.objects.get_for_model(Cohort))
        self.assertEqual(str(f.sponsor_object_id), str(self.cohort.pk))
        self.assertIn(str(self.cohort.pk)[:8], f.slug)          # slug cannot collide across sponsors
        self.assertEqual(f.visibility, "group")                  # never public or members-wide
        self.assertEqual(create_cohort_forum(self.cohort, self.user).pk, f.pk)   # idempotent

    def test_only_cohort_staff_may_create(self):
        stranger = User.objects.create_user(username="stranger", password="x")
        before = Forum.objects.count()
        with self.assertRaises(PermissionDenied):
            create_cohort_forum(self.cohort, stranger)
        self.assertEqual(Forum.objects.count(), before)


class MyDiscussionsAcrossForumsTests(_CohortForumBase):
    """discussions/recent/ also lists Cohort Forum Discussions the member can see."""
    def _recent(self, user):
        r = self._client(user).get("/api/threadworks/discussions/recent/")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        rows = data["results"] if isinstance(data, dict) and "results" in data else data
        return [d["slug"] for d in rows if d["forum_slug"] == self.slug]

    def test_enrolled_learner_sees_it_without_any_forum_membership_row(self):
        self.assertEqual(self._recent(self.learner), [self.discussion.slug])

    def test_alumni_still_see_it(self):
        Enrollment.objects.filter(user=self.learner).update(status=EnrollmentStatus.COMPLETED)
        self.assertEqual(self._recent(self.learner), [self.discussion.slug])

    def test_group_admin_sees_the_forums_they_steward(self):
        self.assertEqual(self._recent(self.user), [self.discussion.slug])

    def test_dropped_and_outsider_do_not(self):
        self.assertEqual(self._recent(self.dropped), [])
        self.assertEqual(self._recent(self.outsider), [])
