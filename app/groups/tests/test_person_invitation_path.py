"""
Characterization tests for the person-invitation path.

These pin what the code does TODAY, so the shared-invitation work (puddlejump
zz/spike-shared-invitation-service.md, shape B) can move or fold in
`InviteLink` without changing behaviour by accident. They describe; they do
not endorse. Where today's behaviour looks like a gap (expiry is ignored; the
invitation and link are joined only by user + group), the test name says so,
and the test is the one to change deliberately when the behaviour changes.

Covered: InvitationService.create_invitation, accept_invite_by_shortcode,
send_batch_invitations; the invite_to_group, invite_info and accept_invite
endpoints; the send_invitation_email task; and the two other callers that build
rows (prospects convert, catalyst activation invite).

Not covered: coalition invitations (test_coalition_invitations.py).
"""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from groups.models import GroupMembership
from groups.models.group import EmailStatus, GroupInvitation, InvitationStatus, InviteLink
from groups.services.groups import GroupService
from groups.services.invitations import InvitationService
from groups.services.memberships import ensure_user_membership
from groups.tasks import send_invitation_email
from profiles.models import UserProfile
from utils.email.mailjet_client import MailjetSendError

User = get_user_model()

FRONTEND = "https://app.example.test"


def _membership(group, user):
    return GroupMembership.objects.filter(
        group=group,
        member_content_type=ContentType.objects.get_for_model(User),
        member_object_id=user.id,
    ).first()


@override_settings(FRONTEND_URL=FRONTEND)
class PersonInvitationBase(TestCase):
    def setUp(self):
        cache.clear()  # InviteThrottle is 10/min per anon client
        for target in (
            "groups.producers.on_member_joined",
            "groups.producers.on_join_request_submitted",
            "groups.producers.on_join_request_responded",
        ):
            p = patch(target)
            p.start()
            self.addCleanup(p.stop)

        self.owner = User.objects.create_user(username="owner", email="owner@test.com", password="pass")
        # MemberStartupService.run() puts a new member in the default group.
        self.crossroads = GroupService.create_group(
            title="Crossroads", group_type="community", created_by=self.owner,
            visibility="public", slug="crossroads",
        )
        self.group = GroupService.create_group(
            title="Invite Group", group_type="community", created_by=self.owner, visibility="public",
        )
        self.admin = User.objects.create_user(username="admin", email="admin@test.com", password="pass")
        ensure_user_membership(self.group, self.admin, role="admin")

    def ghost(self, email="ghost@test.com"):
        return User.objects.create(username="ghost-" + email.split("@")[0], email=email, is_active=False)

    def active_user(self, name="existing"):
        # email_verified defaults to False; accepting an invitation as an existing user needs it True.
        return User.objects.create_user(
            username=name, email=f"{name}@test.com", password="pass", email_verified=True
        )


class CreateInvitationTests(PersonInvitationBase):
    def test_a_ghost_user_gets_a_pending_invitation_and_a_link_with_the_new_url(self):
        ghost = self.ghost()
        inv, is_existing = InvitationService.create_invitation(
            self.group, ghost, ghost.email, self.admin, "welcome"
        )
        link = InviteLink.objects.get(user=ghost, group=self.group)
        self.assertFalse(is_existing)
        self.assertEqual(inv.invitation_status, InvitationStatus.PENDING)
        self.assertEqual(inv.email_status, EmailStatus.SENDING)
        self.assertEqual(inv.intended_roles, ["member"])
        self.assertEqual(inv.invited_user, ghost)
        self.assertEqual(inv.message, "welcome")
        self.assertFalse(link.is_used)
        self.assertEqual(inv.invite_url, f"{FRONTEND}/app/invitations/accept/{link.shortcode}/new")

    def test_an_active_user_gets_the_url_without_new(self):
        user = self.active_user()
        inv, is_existing = InvitationService.create_invitation(self.group, user, user.email, self.admin)
        link = InviteLink.objects.get(user=user, group=self.group)
        self.assertTrue(is_existing)
        self.assertEqual(inv.invite_url, f"{FRONTEND}/app/invitations/accept/{link.shortcode}")

    def test_the_invitation_url_is_not_stored_on_the_model(self):
        # invite_url is an attribute set after create(); it is not a field,
        # so a fresh read has no URL. The email task rebuilds it from InviteLink.
        user = self.active_user()
        inv, _ = InvitationService.create_invitation(self.group, user, user.email, self.admin)
        self.assertFalse(hasattr(GroupInvitation.objects.get(pk=inv.pk), "invite_url"))

    def test_roles_are_kept_when_given(self):
        ghost = self.ghost()
        inv, _ = InvitationService.create_invitation(
            self.group, ghost, ghost.email, self.admin, roles=["member", "admin"]
        )
        self.assertEqual(inv.intended_roles, ["member", "admin"])

    def test_an_existing_active_member_is_refused(self):
        user = self.active_user()
        ensure_user_membership(self.group, user, role="member")
        with self.assertRaises(ValidationError):
            InvitationService.create_invitation(self.group, user, user.email, self.admin)
        self.assertFalse(GroupInvitation.objects.filter(group=self.group).exists())

    def test_a_pending_invitation_is_resent_not_duplicated(self):
        ghost = self.ghost()
        first, _ = InvitationService.create_invitation(self.group, ghost, ghost.email, self.admin, "one")
        first.email_status = EmailStatus.SENT
        first.save()
        link_before = InviteLink.objects.get(user=ghost, group=self.group)

        second, _ = InvitationService.create_invitation(
            self.group, ghost, ghost.email, self.owner, "two", roles=["member", "admin"]
        )

        self.assertEqual(second.pk, first.pk)
        self.assertEqual(GroupInvitation.objects.filter(group=self.group).count(), 1)
        self.assertEqual(InviteLink.objects.filter(user=ghost, group=self.group).count(), 1)
        second.refresh_from_db()
        self.assertEqual(second.invited_by, self.owner)
        self.assertEqual(second.message, "two")
        self.assertEqual(second.email_status, EmailStatus.SENDING)  # reset for the resend
        self.assertEqual(second.intended_roles, ["member", "admin"])
        self.assertEqual(InviteLink.objects.get(user=ghost, group=self.group).pk, link_before.pk)

    def test_a_resend_with_no_link_makes_a_fresh_one(self):
        ghost = self.ghost()
        InvitationService.create_invitation(self.group, ghost, ghost.email, self.admin)
        InviteLink.objects.all().delete()
        inv, _ = InvitationService.create_invitation(self.group, ghost, ghost.email, self.admin)
        link = InviteLink.objects.get(user=ghost, group=self.group)
        self.assertTrue(inv.invite_url.endswith(f"/{link.shortcode}/new"))

    def test_a_circle_may_invite_only_members_of_its_parent(self):
        circle = GroupService.create_circle(parent=self.group, title="Inner Circle", created_by=self.owner)
        outsider = self.active_user("outsider")
        with self.assertRaises(ValidationError):
            InvitationService.create_invitation(circle, outsider, outsider.email, self.admin)
        ensure_user_membership(self.group, outsider, role="member")
        inv, _ = InvitationService.create_invitation(circle, outsider, outsider.email, self.admin)
        self.assertEqual(inv.group, circle)


class AcceptByShortcodeTests(PersonInvitationBase):
    def invite(self, user, roles=None):
        inv, _ = InvitationService.create_invitation(self.group, user, user.email, self.admin, roles=roles)
        return inv, InviteLink.objects.get(user=user, group=self.group)

    def test_a_ghost_is_activated_made_a_member_and_joined(self):
        ghost = self.ghost()
        inv, link = self.invite(ghost)

        result = InvitationService.accept_invite_by_shortcode(
            link.shortcode, password="s3cretpass!", username="newperson"
        )

        ghost.refresh_from_db()
        self.assertTrue(result["user_was_new"])
        self.assertTrue(ghost.is_active)
        self.assertEqual(ghost.username, "newperson")
        self.assertTrue(ghost.check_password("s3cretpass!"))
        self.assertTrue(ghost.email_verified)
        self.assertTrue(ghost.roles.filter(name="member").exists())
        membership = _membership(self.group, ghost)
        self.assertTrue(membership.is_active)
        self.assertFalse(membership.is_pending)
        self.assertEqual(membership.roles, ["member"])
        self.assertEqual(membership.invited_by, self.admin)
        # MemberStartupService: also a member of the default group, with a profile.
        self.assertTrue(_membership(self.crossroads, ghost).is_active)
        self.assertTrue(UserProfile.objects.filter(user=ghost).exists())
        inv.refresh_from_db()
        link.refresh_from_db()
        self.assertEqual(inv.invitation_status, InvitationStatus.JOINED)
        self.assertTrue(link.is_used)

    def test_intended_roles_become_membership_roles_with_member_added(self):
        ghost = self.ghost()
        _, link = self.invite(ghost, roles=["admin"])
        InvitationService.accept_invite_by_shortcode(link.shortcode, password="s3cretpass!", username="adminperson")
        self.assertEqual(_membership(self.group, ghost).roles, ["member", "admin"])

    def test_an_active_user_joins_when_logged_in_as_the_invitee(self):
        user = self.active_user()
        inv, link = self.invite(user)
        result = InvitationService.accept_invite_by_shortcode(link.shortcode, authenticated_user=user)
        self.assertFalse(result["user_was_new"])
        self.assertTrue(_membership(self.group, user).is_active)
        inv.refresh_from_db()
        self.assertEqual(inv.invitation_status, InvitationStatus.JOINED)

    def test_an_inactive_prior_membership_is_reactivated_and_roles_merged(self):
        user = self.active_user()
        ensure_user_membership(self.group, user, role="member")
        m = _membership(self.group, user)
        m.is_active = False
        m.save()
        _, link = self.invite(user, roles=["member", "steward"])
        InvitationService.accept_invite_by_shortcode(link.shortcode, authenticated_user=user)
        m.refresh_from_db()
        self.assertTrue(m.is_active)
        self.assertIn("steward", m.roles)

    def test_each_refusal_says_why_and_changes_nothing(self):
        user = self.active_user()
        ghost = self.ghost()
        other = self.active_user("other")
        _, user_link = self.invite(user)
        _, ghost_link = self.invite(ghost)
        accept = InvitationService.accept_invite_by_shortcode

        cases = [
            ("unknown shortcode", dict(shortcode="nope"), "Invalid or expired invite link"),
            ("ghost without username and password", dict(shortcode=ghost_link.shortcode), "Username and password required"),
            ("ghost with a bad username", dict(shortcode=ghost_link.shortcode, username="a!", password="x"), "Invalid username format"),
            ("existing user not logged in", dict(shortcode=user_link.shortcode), "Authentication required"),
            ("existing user, wrong login", dict(shortcode=user_link.shortcode, authenticated_user=other), "for a different user"),
        ]
        for label, kwargs, expected in cases:
            with self.subTest(label), self.assertRaisesMessage(ValidationError, expected):
                accept(**kwargs)
        self.assertEqual(GroupInvitation.objects.filter(invitation_status=InvitationStatus.JOINED).count(), 0)

    def test_a_taken_username_is_refused(self):
        self.active_user("taken")
        ghost = self.ghost()
        _, link = self.invite(ghost)
        with self.assertRaisesMessage(ValidationError, "Username already taken"):
            InvitationService.accept_invite_by_shortcode(link.shortcode, password="x", username="taken")

    def test_an_unverified_email_cannot_join(self):
        user = self.active_user()
        user.email_verified = False
        user.save()
        _, link = self.invite(user)
        with self.assertRaisesMessage(ValidationError, "verify your email"):
            InvitationService.accept_invite_by_shortcode(link.shortcode, authenticated_user=user)

    def test_a_used_link_cannot_be_used_again(self):
        user = self.active_user()
        _, link = self.invite(user)
        InvitationService.accept_invite_by_shortcode(link.shortcode, authenticated_user=user)
        with self.assertRaisesMessage(ValidationError, "already been used"):
            InvitationService.accept_invite_by_shortcode(link.shortcode, authenticated_user=user)

    def test_a_link_with_no_pending_invitation_is_refused(self):
        user = self.active_user()
        inv, link = self.invite(user)
        inv.invitation_status = InvitationStatus.DECLINED
        inv.save()
        with self.assertRaisesMessage(ValidationError, "No pending invitation"):
            InvitationService.accept_invite_by_shortcode(link.shortcode, authenticated_user=user)

    def test_expires_at_is_currently_ignored_on_accept(self):
        # GAP, recorded not endorsed: expires_at exists and is never set or
        # checked by this path. Change this test when expiry is enforced.
        user = self.active_user()
        inv, link = self.invite(user)
        inv.expires_at = timezone.now() - timedelta(days=30)
        inv.save()
        self.assertTrue(inv.is_expired())
        InvitationService.accept_invite_by_shortcode(link.shortcode, authenticated_user=user)
        self.assertTrue(_membership(self.group, user).is_active)

    def test_create_invitation_never_sets_expires_at(self):
        user = self.active_user()
        inv, _ = self.invite(user)
        self.assertIsNone(inv.expires_at)

    def test_the_invitation_is_found_by_user_and_group_not_by_the_link(self):
        # GAP: InviteLink has no FK to GroupInvitation. Accepting uses the
        # first pending invitation for (user, group), so a link opens whichever
        # pending row comes first, whatever invited_email says.
        user = self.active_user()
        _, link = self.invite(user)
        stray = GroupInvitation.objects.create(
            group=self.group, invited_by=self.owner, invited_user=user, invited_email="other@else.test",
        )
        InvitationService.accept_invite_by_shortcode(link.shortcode, authenticated_user=user)
        statuses = set(GroupInvitation.objects.filter(group=self.group, invited_user=user)
                       .values_list("invitation_status", flat=True))
        # exactly one of the two was consumed; the other is still pending
        self.assertEqual(statuses, {InvitationStatus.JOINED, InvitationStatus.PENDING})
        self.assertIn(stray.pk, GroupInvitation.objects.filter(group=self.group).values_list("pk", flat=True))


class SendBatchAndTaskTests(PersonInvitationBase):
    def test_send_batch_queues_one_task_per_invitation_and_records_it(self):
        users = [self.ghost(f"g{i}@test.com") for i in range(2)]
        pairs = [InvitationService.create_invitation(self.group, u, u.email, self.admin) for u in users]
        with patch("groups.tasks.send_invitation_email.apply_async") as apply_async:
            apply_async.return_value.id = "task-123"
            InvitationService.send_batch_invitations(pairs, self.group, self.admin, "")
        self.assertEqual(apply_async.call_count, 2)
        for inv, _ in pairs:
            inv.refresh_from_db()
            self.assertEqual(inv.last_task_id, "task-123")
            self.assertIsNotNone(inv.last_queued_at)

    def test_send_batch_reraises_if_queueing_fails(self):
        ghost = self.ghost()
        pair = InvitationService.create_invitation(self.group, ghost, ghost.email, self.admin)
        with patch("groups.tasks.send_invitation_email.apply_async", side_effect=RuntimeError("broker down")):
            with self.assertRaises(RuntimeError):
                InvitationService.send_batch_invitations([pair], self.group, self.admin, "")

    @patch("utils.email.mailjet_client.send_via_mailjet", return_value="mj-42")
    def test_the_task_rebuilds_the_url_from_the_link_and_marks_sent(self, send):
        ghost = self.ghost()
        inv, _ = InvitationService.create_invitation(self.group, ghost, ghost.email, self.admin, "hello")
        link = InviteLink.objects.get(user=ghost, group=self.group)

        send_invitation_email(inv.id)

        inv.refresh_from_db()
        self.assertEqual(inv.email_status, EmailStatus.SENT)
        self.assertEqual(inv.provider_message_id, "mj-42")
        self.assertIsNone(inv.last_send_error)
        self.assertIsNotNone(inv.sent_at)
        kwargs = send.call_args.kwargs
        self.assertEqual(kwargs["to_email"], ghost.email)
        self.assertEqual(kwargs["subject"], f"You're invited to join {self.group.title}")
        self.assertEqual(kwargs["custom_id"], f"invitation-{inv.id}")
        self.assertIn(f"{FRONTEND}/app/invitations/accept/{link.shortcode}/new", kwargs["html_body"])

    @patch("utils.email.mailjet_client.send_via_mailjet", return_value="mj-1")
    def test_the_task_uses_the_plain_url_for_an_active_user(self, send):
        user = self.active_user()
        inv, _ = InvitationService.create_invitation(self.group, user, user.email, self.admin)
        link = InviteLink.objects.get(user=user, group=self.group)
        send_invitation_email(inv.id)
        html = send.call_args.kwargs["html_body"]
        self.assertIn(f"/app/invitations/accept/{link.shortcode}", html)
        self.assertNotIn(f"/app/invitations/accept/{link.shortcode}/new", html)

    @patch("utils.email.mailjet_client.send_via_mailjet", return_value="mj-1")
    def test_the_task_sends_with_an_empty_url_when_no_unused_link_exists(self, send):
        # GAP: it warns and sends anyway; the email then has no working link.
        user = self.active_user()
        inv, _ = InvitationService.create_invitation(self.group, user, user.email, self.admin)
        InviteLink.objects.filter(user=user, group=self.group).update(is_used=True)
        send_invitation_email(inv.id)
        inv.refresh_from_db()
        self.assertEqual(inv.email_status, EmailStatus.SENT)
        self.assertNotIn("/app/invitations/accept/", send.call_args.kwargs["html_body"])

    @patch("utils.email.mailjet_client.send_via_mailjet", side_effect=MailjetSendError("rejected"))
    def test_a_mailjet_failure_marks_failed_records_the_error_and_retries(self, send):
        ghost = self.ghost()
        inv, _ = InvitationService.create_invitation(self.group, ghost, ghost.email, self.admin)
        with self.assertRaises(Exception):
            send_invitation_email(inv.id)
        inv.refresh_from_db()
        self.assertEqual(inv.email_status, EmailStatus.FAILED)
        self.assertIn("rejected", inv.last_send_error)

    def test_a_missing_invitation_is_logged_and_ignored(self):
        self.assertIsNone(send_invitation_email(999999))


class InviteEndpointTests(PersonInvitationBase):
    def setUp(self):
        super().setUp()
        self.api = APIClient()

    def test_invite_info_returns_group_info_and_whether_the_user_exists(self):
        ghost = self.ghost()
        InvitationService.create_invitation(self.group, ghost, ghost.email, self.admin)
        user = self.active_user()
        InvitationService.create_invitation(self.group, user, user.email, self.admin)
        for u, expected in ((ghost, False), (user, True)):
            link = InviteLink.objects.get(user=u, group=self.group)
            r = self.api.get(f"/api/auth/invite-info/{link.shortcode}")
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertIs(body["is_existing_user"], expected)
            self.assertEqual(body["group"]["slug"], self.group.slug)
            self.assertEqual(body["group"]["title"], self.group.title)
            self.assertEqual(set(body["group"]), {"title", "slug", "profile_image_url"})

    def test_invite_info_unknown_is_404_and_used_is_410(self):
        self.assertEqual(self.api.get("/api/auth/invite-info/nope").status_code, 404)
        user = self.active_user()
        InvitationService.create_invitation(self.group, user, user.email, self.admin)
        link = InviteLink.objects.get(user=user, group=self.group)
        link.is_used = True
        link.save()
        self.assertEqual(self.api.get(f"/api/auth/invite-info/{link.shortcode}").status_code, 410)

    def test_invite_info_ignores_the_invitation_status(self):
        # GAP: only InviteLink.is_used is checked; a declined or joined
        # invitation whose link was never marked used still shows its Group.
        user = self.active_user()
        inv, _ = InvitationService.create_invitation(self.group, user, user.email, self.admin)
        inv.invitation_status = InvitationStatus.DECLINED
        inv.save()
        link = InviteLink.objects.get(user=user, group=self.group)
        self.assertEqual(self.api.get(f"/api/auth/invite-info/{link.shortcode}").status_code, 200)

    def test_accept_endpoint_needs_a_shortcode(self):
        r = self.api.post("/api/auth/accept-invite", {}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Missing shortcode", r.json()["error"])

    def test_accept_endpoint_for_a_new_user_returns_tokens_and_the_group(self):
        ghost = self.ghost()
        InvitationService.create_invitation(self.group, ghost, ghost.email, self.admin)
        link = InviteLink.objects.get(user=ghost, group=self.group)
        r = self.api.post(
            "/api/auth/accept-invite",
            {"shortcode": link.shortcode, "username": "brandnew", "password": "s3cretpass!"},
            format="json",
        )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["user_was_new"])
        self.assertEqual(body["group"]["slug"], self.group.slug)
        self.assertEqual(body["user"]["username"], "brandnew")
        self.assertIn("access", body)
        self.assertIn("refresh", body)

    def test_accept_endpoint_for_an_existing_user_returns_no_tokens(self):
        user = self.active_user()
        InvitationService.create_invitation(self.group, user, user.email, self.admin)
        link = InviteLink.objects.get(user=user, group=self.group)
        self.api.force_authenticate(user)
        r = self.api.post("/api/auth/accept-invite", {"shortcode": link.shortcode}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["user_was_new"])
        self.assertNotIn("access", r.json())
        self.assertTrue(_membership(self.group, user).is_active)

    def test_accept_endpoint_turns_a_refusal_into_400_with_the_message(self):
        r = self.api.post("/api/auth/accept-invite", {"shortcode": "nope"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Invalid or expired invite link", r.json()["error"])

    @patch("groups.tasks.send_invitation_email.apply_async")
    def test_inviting_by_email_makes_a_ghost_an_invitation_and_queues_one_email(self, apply_async):
        apply_async.return_value.id = "t1"
        self.api.force_authenticate(self.admin)
        r = self.api.post(
            f"/api/groups/{self.group.slug}/invite",
            {"invited_emails": ["Fresh@Test.com"], "message": "join us"},
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["invitations_created"], 1)
        inv = GroupInvitation.objects.get(group=self.group)
        self.assertEqual(inv.invitation_status, InvitationStatus.PENDING)
        self.assertFalse(inv.invited_user.is_active)
        self.assertTrue(InviteLink.objects.filter(user=inv.invited_user, group=self.group).exists())
        self.assertEqual(apply_async.call_count, 1)

    @patch("groups.tasks.send_invitation_email.apply_async")
    def test_inviting_a_username_invites_and_silent_add_joins_without_an_invitation(self, apply_async):
        apply_async.return_value.id = "t2"
        invited = self.active_user("invitee")
        added = self.active_user("addee")
        self.api.force_authenticate(self.admin)
        url = f"/api/groups/{self.group.slug}/invite"

        r = self.api.post(url, {"invited_usernames": ["invitee"]}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertTrue(GroupInvitation.objects.filter(group=self.group, invited_user=invited).exists())
        self.assertIsNone(_membership(self.group, invited))

        r = self.api.post(url, {"invited_usernames": ["addee"], "silent_add": True}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["memberships_added"], 1)
        self.assertTrue(_membership(self.group, added).is_active)
        self.assertFalse(GroupInvitation.objects.filter(invited_user=added).exists())

    @patch("groups.tasks.send_invitation_email.apply_async")
    def test_an_unknown_username_is_reported_with_207_and_the_rest_still_go(self, apply_async):
        apply_async.return_value.id = "t4"
        self.active_user("known")
        self.api.force_authenticate(self.admin)
        r = self.api.post(
            f"/api/groups/{self.group.slug}/invite",
            {"invited_usernames": ["known", "nobody"]},
            format="json",
        )
        self.assertEqual(r.status_code, 207, r.content)
        self.assertEqual(r.json()["invitations_created"], 1)
        self.assertEqual(r.json()["errors"][0]["username"], "nobody")

    def test_inviting_needs_something_to_invite_and_the_invite_permission(self):
        self.api.force_authenticate(self.admin)
        r = self.api.post(f"/api/groups/{self.group.slug}/invite", {}, format="json")
        self.assertEqual(r.status_code, 400)

        member = self.active_user("plain")
        ensure_user_membership(self.group, member, role="member")
        self.api.force_authenticate(member)
        r = self.api.post(f"/api/groups/{self.group.slug}/invite", {"invited_emails": ["x@test.com"]}, format="json")
        self.assertEqual(r.status_code, 403)
        self.assertFalse(GroupInvitation.objects.filter(group=self.group).exists())


class OtherCallersTests(PersonInvitationBase):
    """The two callers that do not go through the Group invite view."""

    def test_catalyst_builds_its_own_invitation_and_link_and_both_are_acceptable(self):
        from catalyst.tasks import _get_or_create_activation_invite

        User.objects.create_superuser(username="root", email="root@test.com", password="pass")
        ghost_owner = self.ghost("owner-ghost@test.com")
        ensure_user_membership(self.group, ghost_owner, role="owner", is_active=True)

        url = _get_or_create_activation_invite(self.group)

        inv = GroupInvitation.objects.get(group=self.group, invited_user=ghost_owner)
        link = InviteLink.objects.get(group=self.group, user=ghost_owner)
        self.assertEqual(inv.intended_roles, ["owner"])
        self.assertEqual(inv.email_status, "sent")  # no email goes through the task
        self.assertIn(f"/app/invitations/accept/{link.shortcode}/new?next=", url)

        # a second call reuses both rows
        _get_or_create_activation_invite(self.group)
        self.assertEqual(GroupInvitation.objects.filter(group=self.group, invited_user=ghost_owner).count(), 1)
        self.assertEqual(InviteLink.objects.filter(group=self.group, user=ghost_owner).count(), 1)

        InvitationService.accept_invite_by_shortcode(link.shortcode, password="s3cretpass!", username="catalystowner")
        self.assertEqual(
            _membership(self.group, ghost_owner).roles.count("owner"), 1
        )
        self.assertIn("member", _membership(self.group, ghost_owner).roles)

    def test_catalyst_returns_none_when_the_owner_is_already_active(self):
        from catalyst.tasks import _get_or_create_activation_invite

        self.assertIsNone(_get_or_create_activation_invite(self.group))
        self.assertFalse(GroupInvitation.objects.filter(group=self.group).exists())

    @patch("groups.tasks.send_invitation_email.apply_async")
    def test_prospect_convert_invites_the_contact_as_member_and_admin(self, apply_async):
        from prospects.models import BusinessProspect

        apply_async.return_value.id = "t3"
        root = User.objects.create_superuser(username="root", email="root@test.com", password="pass")
        BusinessProspect.objects.create(
            name="Acme Co", slug="acme-co", primary_contact_name="Pat", primary_contact_email="pat@acme.test",
        )
        api = APIClient()
        api.force_authenticate(root)

        r = api.post(
            "/api/prospects/acme-co/convert/",
            {"title": "Acme Co", "group_type": "community", "slug": "acme-co-group"},
            format="json",
        )

        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["contact_invited"])
        inv = GroupInvitation.objects.get(group__slug="acme-co-group")
        self.assertEqual(inv.intended_roles, ["member", "admin"])
        self.assertEqual(inv.invited_email, "pat@acme.test")
        self.assertFalse(inv.invited_user.is_active)
        self.assertEqual(inv.invited_by, root)
        self.assertEqual(apply_async.call_count, 1)
        self.assertTrue(InviteLink.objects.filter(user=inv.invited_user, group=inv.group).exists())
