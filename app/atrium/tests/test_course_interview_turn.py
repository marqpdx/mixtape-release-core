"""A Course interview Dialogue's turn reads a copy of one folder; every other turn is untouched
(build plan unit D1, the guarded call in atrium.turns.run_turn; CTO sign-off 2026-12-09)."""

from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.contenttypes.models import ContentType
from django.test import override_settings

from atrium import turns
from atrium.models import Dialogue, DialogueEntry, DialogueEntryStatus, DialogueRole
from atrium.tests.test_ai_service import CLAUDE, DialogueTestCase, _events
from earthlab import interview_service
from earthlab.choices import CourseStatus
from earthlab.models import Course
from groups.models import Group
from groups.models.dec_enums import GroupType
from groups.services.groups import GroupService
from initiatives.models import ActionRunStatus


class InterviewTurnTests(DialogueTestCase):
    def setUp(self):
        super().setUp()
        self.runtime = self._ready()
        group = GroupService.create_group(
            title="Turn Group", group_type=GroupType.COMMUNITY, created_by=self.user, slug="turn-group")
        self.course = Course.objects.create(
            title="Craft", slug="craft", status=CourseStatus.DRAFT,
            sponsor_content_type=ContentType.objects.get_for_model(Group), sponsor_object_id=group.id)

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pj = Path(tmp.name) / "pj"
        self.src = self.pj / interview_service.SOURCE_DIR
        self.src.mkdir(parents=True)
        (self.src / "course-a.md").write_text("# A\n", encoding="utf-8")
        record = self.pj / interview_service.RECORD_FILE
        record.parent.mkdir(parents=True)
        record.write_text("the record\n", encoding="utf-8")
        self.root = Path(tmp.name) / "dialogues"
        ov = override_settings(
            COURSE_INTERVIEW_COURSE_SLUGS=("craft",), PUDDLEJUMP_PATH=str(self.pj), ATRIUM_DIALOGUE_ROOT=str(self.root),
            COURSE_INTERVIEW_STAGING=False, COURSE_INTERVIEW_SOURCE_DIR="")  # not whatever the .env says
        ov.enable()
        self.addCleanup(ov.disable)

    def _start(self, dialogue, message="hello"):
        with patch("atrium.tasks.run_dialogue_turn.apply_async"), self.captureOnCommitCallbacks(execute=True):
            return turns.start_turn(dialogue, self.user, message, CLAUDE)

    def test_an_interview_turn_finds_the_copy_in_its_working_folder(self):
        interview = interview_service.ensure_dialogue(self.course, self.user)
        reply = self._start(interview)
        seen = {}

        def fake(provider, prompt, *, cwd, runtime, resume_id):
            seen["trial"] = (Path(cwd) / "trial" / "course-a.md").read_text(encoding="utf-8")
            seen["record"] = (Path(cwd) / "record.md").read_text(encoding="utf-8")
            seen["cwd"] = cwd
            yield ("delta", "ok")
        with patch.object(turns, "_provider_events", fake):
            self.assertEqual(turns.run_turn(str(reply.id)), "done")
        self.assertEqual(seen["trial"], "# A\n")
        self.assertEqual(seen["record"], "the record\n")
        self.assertEqual(seen["cwd"], str(self.root / str(interview.id)))

    def test_a_plain_dialogue_turn_prepares_nothing(self):
        reply = self._start(self.dialogue)
        fake = _events(("delta", "ok"))
        with patch.object(turns, "_provider_events", fake):
            self.assertEqual(turns.run_turn(str(reply.id)), "done")
        cwd = Path(fake.calls[0]["cwd"])
        self.assertEqual(list(cwd.iterdir()), [])          # still the empty folder Atrium always made

    def test_an_unreachable_folder_stops_the_turn_and_keeps_the_message(self):
        interview = interview_service.ensure_dialogue(self.course, self.user)
        reply = self._start(interview, "first question")
        fake = _events(("delta", "never"))
        with override_settings(PUDDLEJUMP_PATH=None), patch.object(turns, "_provider_events", fake):
            self.assertEqual(turns.run_turn(str(reply.id)), "failed")
        reply.refresh_from_db()
        self.assertEqual((reply.status, reply.error_code), (DialogueEntryStatus.FAILED, "failed"))
        self.assertEqual(reply.action_run.status, ActionRunStatus.FAILED)
        self.assertEqual(fake.calls, [])                    # the agent was never started
        self.assertTrue(DialogueEntry.objects.filter(
            dialogue=interview, role=DialogueRole.USER, content="first question").exists())

    # --- D2: the editing tools reach only an interview turn, and only with staging on ---
    def test_an_interview_turn_gets_the_editing_tools_only_with_staging_on(self):
        from claude import service as claude_service

        interview = interview_service.ensure_dialogue(self.course, self.user)
        with override_settings(COURSE_INTERVIEW_STAGING=False):
            reply = self._start(interview)
            fake = _events(("delta", "ok"))
            with patch.object(turns, "_provider_events", fake):
                turns.run_turn(str(reply.id))
            self.assertNotIn("tools", fake.calls[0])      # nothing extra: Atrium's read-only default
        with override_settings(COURSE_INTERVIEW_STAGING=True, RUNTIME_POOL_GROUP=_my_group()):
            reply = self._start(interview, "second")
            fake = _events(("delta", "ok"))
            with patch.object(turns, "_provider_events", fake):
                self.assertEqual(turns.run_turn(str(reply.id)), "done")
            self.assertEqual(fake.calls[0]["tools"], claude_service.STAGING_TOOLS)
            self.assertNotIn("Bash", fake.calls[0]["tools"])

    def test_a_plain_dialogue_never_gets_the_editing_tools_even_with_staging_on(self):
        with override_settings(COURSE_INTERVIEW_STAGING=True):
            reply = self._start(self.dialogue)
            fake = _events(("delta", "ok"))
            with patch.object(turns, "_provider_events", fake):
                turns.run_turn(str(reply.id))
        self.assertNotIn("tools", fake.calls[0])

    def test_a_folder_outside_the_runtime_group_stops_an_editing_turn_with_a_reason(self):
        interview = interview_service.ensure_dialogue(self.course, self.user)
        reply = self._start(interview)
        fake = _events(("delta", "never"))
        with override_settings(COURSE_INTERVIEW_STAGING=True, RUNTIME_POOL_GROUP="no-such-runtime-group-xyz"), \
                patch.object(turns, "_provider_events", fake):
            self.assertEqual(turns.run_turn(str(reply.id)), "failed")
        self.assertEqual(fake.calls, [])                    # the agent was never started

    def test_an_editing_turn_records_what_the_agent_changed_even_when_the_turn_fails(self):
        interview = interview_service.ensure_dialogue(self.course, self.user)
        reply = self._start(interview)

        def agent_edits(provider, prompt, *, cwd, runtime, resume_id, **extra):
            (Path(cwd) / "trial" / "course-a.md").write_text("# A\n\nAgreed summary.\n", encoding="utf-8")
            yield ("error", "the model stopped")             # a failed turn still leaves its edit behind
        with override_settings(COURSE_INTERVIEW_STAGING=True, RUNTIME_POOL_GROUP=_my_group()), \
                patch.object(turns, "_provider_events", agent_edits):
            self.assertEqual(turns.run_turn(str(reply.id)), "failed")
        meta = interview_service._relationship_for_course(self.course).metadata
        self.assertEqual([t["entry"] for t in meta[interview_service.TURNS_KEY]], [str(reply.id)])
        self.assertIn("+Agreed summary.", meta[interview_service.STAGED_KEY][0]["diff"])
        # trial/ in the real folder is untouched.
        self.assertEqual((self.src / "course-a.md").read_text(encoding="utf-8"), "# A\n")

    def test_the_next_turn_still_sees_what_the_agent_staged(self):
        interview = interview_service.ensure_dialogue(self.course, self.user)
        seen = {}

        def agent(provider, prompt, *, cwd, runtime, resume_id, **extra):
            path = Path(cwd) / "trial" / "course-a.md"
            seen.setdefault("reads", []).append(path.read_text(encoding="utf-8"))
            if len(seen["reads"]) == 1:
                path.write_text("# A\n\nStaged.\n", encoding="utf-8")
            yield ("delta", "ok")
        with override_settings(COURSE_INTERVIEW_STAGING=True, RUNTIME_POOL_GROUP=_my_group()), \
                patch.object(turns, "_provider_events", agent):
            self.assertEqual(turns.run_turn(str(self._start(interview, "one").id)), "done")
            self.assertEqual(turns.run_turn(str(self._start(interview, "two").id)), "done")
        self.assertEqual(seen["reads"], ["# A\n", "# A\n\nStaged.\n"])


def _my_group() -> str:
    """A group this test process belongs to, standing in for the runtime pool group."""
    import grp
    import os

    return grp.getgrgid(os.getgid()).gr_name
