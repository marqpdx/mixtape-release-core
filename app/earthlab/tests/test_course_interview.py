# The Course interview's Dialogue (build plan unit D1): linked to a Course by a course_interview
# Relationship, as the Packet is; its working folder is a hash-synced copy of one Puddlejump folder.
# Synthetic data only; the Puddlejump folder is a temporary one. puddlejump
# zz/build-plan-course-interview-in-mixtape-2026-12-09.md.
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from atrium.models import Dialogue
from earthlab import interview_service
from earthlab.choices import CourseStatus
from earthlab.models import Course
from groups.models import Group
from groups.models.dec_enums import GroupType
from groups.services.groups import GroupService
from relations.models import Relationship


class InterviewTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.steward = User.objects.create_user(username="iv-steward", password="x")
        self.outsider = User.objects.create_user(username="iv-outsider", password="x")
        self.group = GroupService.create_group(
            title="Interview Group", group_type=GroupType.COMMUNITY, created_by=self.steward, slug="interview-group")
        gct = ContentType.objects.get_for_model(Group)
        self.course = Course.objects.create(
            title="Craft", slug="craft", status=CourseStatus.DRAFT,
            sponsor_content_type=gct, sponsor_object_id=self.group.id)
        self.other = Course.objects.create(
            title="Other", slug="other", status=CourseStatus.DRAFT,
            sponsor_content_type=gct, sponsor_object_id=self.group.id)
        self.api = APIClient()
        self.url = "/api/earthlab/interview-group/courses/craft/interview"

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pj = Path(self.tmp.name)
        self.src = self.pj / interview_service.SOURCE_DIR
        (self.src / "lessons").mkdir(parents=True)
        (self.src / "course-a.md").write_text("# A\n", encoding="utf-8")
        (self.src / "lessons" / "lesson-b.md").write_text("# B\n", encoding="utf-8")
        (self.src / "_lesson-c.md").write_text("# C\n", encoding="utf-8")
        (self.src / "notes.txt").write_text("not markdown", encoding="utf-8")
        rec = self.pj / interview_service.RECORD_FILE
        rec.parent.mkdir(parents=True)
        rec.write_text("the record\n", encoding="utf-8")
        enabled = override_settings(
            COURSE_INTERVIEW_COURSE_SLUGS=("craft",), PUDDLEJUMP_PATH=str(self.pj),
            COURSE_INTERVIEW_STAGING=False, COURSE_INTERVIEW_SOURCE_DIR="")  # not whatever the .env says
        enabled.enable()
        self.addCleanup(enabled.disable)

    # --- the folder it reads, and the temporary reset command ---
    def test_the_outline_says_which_folder_and_files_are_read(self):
        tree = interview_service.outline(self.course)
        self.assertEqual(tree["folder"], str(interview_service.SOURCE_DIR))
        self.assertEqual(tree["file_count"], len(tree["files"]))
        self.assertIn("course-a.md", tree["files"])

    def test_another_folder_can_be_named_and_is_read_instead(self):
        other = self.pj / "trials" / "second"
        other.mkdir(parents=True)
        (other / "course-z.md").write_text("# Z\n", encoding="utf-8")
        with override_settings(COURSE_INTERVIEW_SOURCE_DIR="trials/second"):
            tree = interview_service.outline(self.course)
        self.assertEqual(tree["folder"], "trials/second")
        self.assertEqual(tree["files"], ["course-z.md"])

    def test_a_folder_outside_puddlejump_is_refused(self):
        for bad in ("/etc", "../elsewhere", "a/../../b"):
            with override_settings(COURSE_INTERVIEW_SOURCE_DIR=bad), self.assertRaises(interview_service.InterviewError):
                interview_service.source_dir()

    def test_the_reset_command_starts_the_interview_over(self):
        from io import StringIO

        from django.core.management import call_command

        interview_service.ensure_dialogue(self.course, self.steward)
        self.assertIsNotNone(interview_service.get_dialogue(self.course))
        call_command("reset_course_interview", "craft", stdout=StringIO())
        self.assertIsNone(interview_service.get_dialogue(self.course))
        out = StringIO()
        call_command("reset_course_interview", "craft", "--files", stdout=out)
        self.assertIn("course-a.md", out.getvalue())

    # --- the service ---
    def test_ensure_dialogue_creates_once_and_links_by_relationship(self):
        self.assertIsNone(interview_service.get_dialogue(self.course))
        a = interview_service.ensure_dialogue(self.course, self.steward)
        b = interview_service.ensure_dialogue(self.course, self.steward)
        self.assertEqual(a.id, b.id)
        self.assertIsNone(a.initiative_id)
        self.assertEqual(a.sponsor_object_id, self.group.id)
        self.assertEqual(a.member.user_id, self.steward.id)
        self.assertIn("record.md", a.session_context)
        self.assertEqual(Relationship.objects.filter(relationship_type__slug="course_interview").count(), 1)
        self.assertEqual(Dialogue.objects.count(), 1)
        self.assertEqual(interview_service.course_for_dialogue(a).id, self.course.id)

    def test_it_is_off_for_a_course_that_is_not_named(self):
        with self.assertRaises(interview_service.InterviewError):
            interview_service.ensure_dialogue(self.other, self.steward)
        self.assertEqual(Dialogue.objects.count(), 0)

    def test_it_is_off_by_default(self):
        with override_settings(COURSE_INTERVIEW_COURSE_SLUGS=()):
            with self.assertRaises(interview_service.InterviewError):
                interview_service.ensure_dialogue(self.course, self.steward)

    def test_another_dialogue_is_no_interview(self):
        d = interview_service.ensure_dialogue(self.course, self.steward)
        plain = Dialogue.objects.create(member=d.member, title="plain")
        self.assertIsNone(interview_service.course_for_dialogue(plain))
        with tempfile.TemporaryDirectory() as cwd:
            self.assertEqual(interview_service.prepare_workdir(plain, cwd), {})
            self.assertEqual(list(Path(cwd).iterdir()), [])

    # --- the working folder ---
    def test_prepare_workdir_copies_markdown_and_the_record_and_nothing_else(self):
        d = interview_service.ensure_dialogue(self.course, self.steward)
        with tempfile.TemporaryDirectory() as cwd:
            out = interview_service.prepare_workdir(d, cwd)
            names = sorted(str(p.relative_to(cwd)) for p in Path(cwd).rglob("*") if p.is_file())
            self.assertEqual(names, ["record.md", "trial/_lesson-c.md", "trial/course-a.md", "trial/lessons/lesson-b.md"])
            self.assertEqual(out, {"files": 4, "written": 4, "removed": 0, "staged": 0})
            self.assertEqual((Path(cwd) / "record.md").read_text(encoding="utf-8"), "the record\n")

    def test_an_interview_made_earlier_gets_the_current_instruction_on_its_next_turn(self):
        d = interview_service.ensure_dialogue(self.course, self.steward)
        Dialogue.objects.filter(pk=d.pk).update(session_context="an older instruction")
        d.refresh_from_db()
        with tempfile.TemporaryDirectory() as cwd:
            interview_service.prepare_workdir(d, cwd)
        d.refresh_from_db()
        self.assertEqual(d.session_context, interview_service.INTERVIEW_CONTEXT)

    def test_a_second_sync_writes_only_what_changed_and_drops_what_was_removed(self):
        d = interview_service.ensure_dialogue(self.course, self.steward)
        with tempfile.TemporaryDirectory() as cwd:
            interview_service.prepare_workdir(d, cwd)
            self.assertEqual(interview_service.prepare_workdir(d, cwd)["written"], 0)
            (self.src / "course-a.md").write_text("# A changed\n", encoding="utf-8")
            (self.src / "lessons" / "lesson-b.md").unlink()
            out = interview_service.prepare_workdir(d, cwd)
            self.assertEqual((out["written"], out["removed"]), (1, 1))
            self.assertFalse((Path(cwd) / "trial" / "lessons" / "lesson-b.md").exists())
            self.assertEqual((Path(cwd) / "trial" / "course-a.md").read_text(encoding="utf-8"), "# A changed\n")

    def test_a_symlink_in_the_source_is_not_followed(self):
        d = interview_service.ensure_dialogue(self.course, self.steward)
        outside = self.pj / "secret.md"
        outside.write_text("outside\n", encoding="utf-8")
        (self.src / "link.md").symlink_to(outside)
        with tempfile.TemporaryDirectory() as cwd:
            interview_service.prepare_workdir(d, cwd)
            self.assertFalse((Path(cwd) / "trial" / "link.md").exists())

    def test_an_unreachable_folder_is_a_stated_error_not_a_silent_one(self):
        d = interview_service.ensure_dialogue(self.course, self.steward)
        with override_settings(PUDDLEJUMP_PATH=None), tempfile.TemporaryDirectory() as cwd:
            with self.assertRaises(interview_service.InterviewError):
                interview_service.prepare_workdir(d, cwd)
        (self.src / "course-a.md").unlink(); (self.src / "lessons" / "lesson-b.md").unlink(); (self.src / "_lesson-c.md").unlink()
        import shutil
        shutil.rmtree(self.src)
        with tempfile.TemporaryDirectory() as cwd:
            with self.assertRaises(interview_service.InterviewError):
                interview_service.prepare_workdir(d, cwd)

    # --- staging (D2): what the agent changed in its copy survives the next sync ---
    def _synced(self):
        d = interview_service.ensure_dialogue(self.course, self.steward)
        cwd = tempfile.TemporaryDirectory()
        self.addCleanup(cwd.cleanup)
        interview_service.prepare_workdir(d, cwd.name)
        return d, Path(cwd.name)

    def _base(self):
        return interview_service._relationship_for_course(self.course).metadata[interview_service.BASE_KEY]

    def test_the_first_sync_records_a_base_snapshot_beside_the_phase(self):
        d, cwd = self._synced()
        self.assertEqual(sorted(self._base()), ["_lesson-c.md", "course-a.md", "lessons/lesson-b.md"])
        interview_service.set_phase(self.course, "prep")
        interview_service.prepare_workdir(d, cwd)
        meta = interview_service._relationship_for_course(self.course).metadata
        self.assertEqual((meta["phase"], len(meta[interview_service.BASE_KEY])), ("prep", 3))

    def test_a_file_the_agent_changed_is_not_overwritten_by_the_next_sync(self):
        d, cwd = self._synced()
        (cwd / "trial" / "course-a.md").write_text("# A, the agent's version\n", encoding="utf-8")
        out = interview_service.prepare_workdir(d, cwd)
        self.assertEqual((out["staged"], out["written"]), (1, 0))
        self.assertEqual((cwd / "trial" / "course-a.md").read_text(encoding="utf-8"), "# A, the agent's version\n")
        # The base still says what the copy was made from, so a later review can see what changed.
        self.assertEqual(self._base()["course-a.md"], interview_service._digest(self.src / "course-a.md"))

    def test_an_unchanged_file_still_follows_trial_while_another_is_staged(self):
        d, cwd = self._synced()
        (cwd / "trial" / "course-a.md").write_text("# staged\n", encoding="utf-8")
        (self.src / "lessons" / "lesson-b.md").write_text("# B edited in trial\n", encoding="utf-8")
        out = interview_service.prepare_workdir(d, cwd)
        self.assertEqual((out["staged"], out["written"]), (1, 1))
        self.assertEqual((cwd / "trial" / "lessons" / "lesson-b.md").read_text(encoding="utf-8"), "# B edited in trial\n")
        self.assertEqual(self._base()["lessons/lesson-b.md"], interview_service._digest(self.src / "lessons" / "lesson-b.md"))

    def test_a_file_the_agent_removed_is_not_put_back(self):
        d, cwd = self._synced()
        (cwd / "trial" / "lessons" / "lesson-b.md").unlink()
        out = interview_service.prepare_workdir(d, cwd)
        self.assertEqual((out["staged"], out["written"]), (1, 0))
        self.assertFalse((cwd / "trial" / "lessons" / "lesson-b.md").exists())
        self.assertIn("lessons/lesson-b.md", self._base())

    def test_a_file_the_agent_added_is_kept_and_one_trial_dropped_is_removed(self):
        d, cwd = self._synced()
        (cwd / "trial" / "module-new.md").write_text("# New module\n", encoding="utf-8")
        (self.src / "_lesson-c.md").unlink()
        out = interview_service.prepare_workdir(d, cwd)
        self.assertEqual((out["staged"], out["removed"]), (1, 1))
        self.assertTrue((cwd / "trial" / "module-new.md").exists())
        self.assertFalse((cwd / "trial" / "_lesson-c.md").exists())
        self.assertNotIn("module-new.md", self._base())

    def test_a_file_trial_dropped_that_the_agent_had_changed_is_kept(self):
        d, cwd = self._synced()
        (cwd / "trial" / "_lesson-c.md").write_text("# C, changed by the agent\n", encoding="utf-8")
        (self.src / "_lesson-c.md").unlink()
        out = interview_service.prepare_workdir(d, cwd)
        self.assertEqual((out["staged"], out["removed"]), (1, 0))
        self.assertTrue((cwd / "trial" / "_lesson-c.md").exists())

    def test_an_interview_made_before_staging_is_brought_in_line_on_its_first_sync(self):
        d = interview_service.ensure_dialogue(self.course, self.steward)
        with tempfile.TemporaryDirectory() as cwd:
            (Path(cwd) / "trial").mkdir()
            (Path(cwd) / "trial" / "course-a.md").write_text("# A, stale\n", encoding="utf-8")
            (Path(cwd) / "trial" / "gone.md").write_text("# no longer in trial\n", encoding="utf-8")
            out = interview_service.prepare_workdir(d, cwd)
            self.assertEqual((out["staged"], out["removed"]), (0, 1))
            self.assertEqual((Path(cwd) / "trial" / "course-a.md").read_text(encoding="utf-8"), "# A\n")
            self.assertFalse((Path(cwd) / "trial" / "gone.md").exists())

    def test_a_vanished_copy_is_rebuilt_from_trial_with_a_warning(self):
        import shutil
        d, cwd = self._synced()
        shutil.rmtree(cwd / "trial")
        with self.assertLogs("earthlab.interview_service", level="WARNING") as logs:
            out = interview_service.prepare_workdir(d, cwd)
        self.assertTrue(any("staged work in it is lost" in line for line in logs.output))
        self.assertEqual((out["staged"], out["written"]), (0, 3))  # the record was not lost
        self.assertTrue((cwd / "trial" / "lessons" / "lesson-b.md").exists())

    def test_a_link_in_the_copy_is_replaced_and_never_written_through(self):
        d, cwd = self._synced()
        outside = self.pj / "outside.md"
        outside.write_text("outside\n", encoding="utf-8")
        target = cwd / "trial" / "course-a.md"
        target.unlink()
        target.symlink_to(outside)
        (self.src / "course-a.md").write_text("# A edited in trial\n", encoding="utf-8")
        interview_service.prepare_workdir(d, cwd)
        self.assertEqual(outside.read_text(encoding="utf-8"), "outside\n")
        self.assertFalse(target.is_symlink())
        self.assertEqual(target.read_text(encoding="utf-8"), "# A edited in trial\n")

    def test_a_linked_folder_in_the_copy_is_refused_and_removed(self):
        d, cwd = self._synced()
        outside = self.pj / "outside-dir"
        outside.mkdir()
        (cwd / "trial" / "lessons" / "lesson-b.md").unlink()
        (cwd / "trial" / "lessons").rmdir()
        (cwd / "trial" / "lessons").symlink_to(outside)
        with self.assertLogs("earthlab.interview_service", level="WARNING"):
            out = interview_service.prepare_workdir(d, cwd)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertFalse((cwd / "trial" / "lessons").is_symlink())

    def test_the_record_is_always_put_back_as_it_is(self):
        d, cwd = self._synced()
        (cwd / "record.md").write_text("tampered\n", encoding="utf-8")
        interview_service.prepare_workdir(d, cwd)
        self.assertEqual((cwd / "record.md").read_text(encoding="utf-8"), "the record\n")

    def test_the_sync_never_touches_trial_itself(self):
        before = {p.name: p.read_bytes() for p in self.src.rglob("*") if p.is_file()}
        d, cwd = self._synced()
        (cwd / "trial" / "course-a.md").write_text("# changed\n", encoding="utf-8")
        interview_service.prepare_workdir(d, cwd)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.src.rglob("*") if p.is_file()})

    # --- staging switch (D2): off by default; when on, the folders open for the agent ---
    def test_staging_is_off_by_default_and_the_instruction_is_the_read_only_one(self):
        self.assertFalse(interview_service.staging_enabled())
        self.assertEqual(interview_service.interview_context(), interview_service.INTERVIEW_CONTEXT)
        self.assertIn("you can only read", interview_service.INTERVIEW_CONTEXT)
        d = interview_service.ensure_dialogue(self.course, self.steward)
        self.assertIsNone(interview_service.turn_tools(d))

    def test_with_staging_on_the_instruction_and_tools_change_for_an_interview_only(self):
        from claude import service as claude_service
        d = interview_service.ensure_dialogue(self.course, self.steward)
        plain = Dialogue.objects.create(member=d.member, title="plain")
        with override_settings(COURSE_INTERVIEW_STAGING=True):
            context = interview_service.interview_context()
            self.assertIn("You can now change files", context)
            self.assertNotIn("you can only read", context)
            self.assertEqual(interview_service.turn_tools(d), claude_service.STAGING_TOOLS)
            self.assertIsNone(interview_service.turn_tools(plain))
            with tempfile.TemporaryDirectory() as cwd, override_settings(RUNTIME_POOL_GROUP=self._my_group()):
                interview_service.prepare_workdir(d, cwd)
            d.refresh_from_db()
            self.assertEqual(d.session_context, context)   # an interview made read-only is updated on its next turn

    @staticmethod
    def _my_group():
        import grp
        import os
        return grp.getgrgid(os.getgid()).gr_name

    def test_staging_makes_the_copy_group_writable_and_off_leaves_it_alone(self):
        d = interview_service.ensure_dialogue(self.course, self.steward)
        with tempfile.TemporaryDirectory() as cwd:
            interview_service.prepare_workdir(d, cwd)
            self.assertEqual((Path(cwd) / "trial" / "course-a.md").stat().st_mode & 0o777, 0o644)
        with override_settings(COURSE_INTERVIEW_STAGING=True, RUNTIME_POOL_GROUP=self._my_group()):
            with tempfile.TemporaryDirectory() as cwd:
                interview_service.prepare_workdir(d, cwd)
                for folder in (Path(cwd), Path(cwd) / "trial", Path(cwd) / "trial" / "lessons"):
                    self.assertTrue(folder.stat().st_mode & 0o020, folder)      # group-writable
                for f in (Path(cwd) / "trial" / "course-a.md", Path(cwd) / "trial" / "lessons" / "lesson-b.md"):
                    self.assertEqual(f.stat().st_mode & 0o777, 0o664)
                self.assertEqual((Path(cwd) / "record.md").stat().st_mode & 0o777, 0o644)  # the record is not for editing
                # A later sync keeps them so, including a file copied before staging was on.
                os.chmod(Path(cwd) / "trial" / "course-a.md", 0o644)
                interview_service.prepare_workdir(d, cwd)
                self.assertEqual((Path(cwd) / "trial" / "course-a.md").stat().st_mode & 0o777, 0o664)

    def test_a_missing_runtime_group_stops_staging_with_a_stated_reason(self):
        d = interview_service.ensure_dialogue(self.course, self.steward)
        with override_settings(COURSE_INTERVIEW_STAGING=True, RUNTIME_POOL_GROUP="no-such-runtime-group-xyz"):
            with tempfile.TemporaryDirectory() as cwd, self.assertRaises(interview_service.InterviewError) as ctx:
                interview_service.prepare_workdir(d, cwd)
        self.assertIn("does not exist", str(ctx.exception))

    def test_a_folder_in_the_wrong_group_stops_staging_when_it_cannot_be_fixed(self):
        import grp
        d = interview_service.ensure_dialogue(self.course, self.steward)
        mine = os.getgid()
        other = next((g.gr_gid for g in grp.getgrall() if g.gr_gid not in os.getgroups() and g.gr_gid != mine), None)
        if other is None:
            self.skipTest("no group this process is outside of")
        name = grp.getgrgid(other).gr_name
        with override_settings(COURSE_INTERVIEW_STAGING=True, RUNTIME_POOL_GROUP=name):
            with tempfile.TemporaryDirectory() as cwd, self.assertRaises(interview_service.InterviewError) as ctx:
                interview_service.prepare_workdir(d, cwd)
        self.assertIn("not in the group", str(ctx.exception))

    # --- what the agent changed (D2): per turn, and staged in all, kept in the Relationship's metadata ---
    def _staging(self):
        ov = override_settings(COURSE_INTERVIEW_STAGING=True, RUNTIME_POOL_GROUP=self._my_group())
        ov.enable()
        self.addCleanup(ov.disable)

    def _meta(self):
        return interview_service._relationship_for_course(self.course).metadata

    def test_a_turn_records_what_the_agent_changed_and_what_is_staged_in_all(self):
        self._staging()
        d, cwd = self._synced()
        trial = cwd / "trial"
        before = interview_service.copy_before_turn(d, cwd)
        (trial / "course-a.md").write_text("# A\n\nNew summary.\n", encoding="utf-8")
        (trial / "module-new.md").write_text("# New module\n", encoding="utf-8")
        (trial / "lessons" / "lesson-b.md").unlink()
        out = interview_service.after_turn(d, cwd, before, "11111111-1111-1111-1111-111111111111")
        self.assertEqual(out, {"turn": 3, "staged": 3})
        turn = self._meta()[interview_service.TURNS_KEY][0]
        self.assertEqual(turn["entry"], "11111111-1111-1111-1111-111111111111")
        self.assertEqual({(c["file"], c["status"]) for c in turn["changes"]},
                         {("course-a.md", "changed"), ("module-new.md", "added"), ("lessons/lesson-b.md", "removed")})
        diff = next(c["diff"] for c in turn["changes"] if c["file"] == "course-a.md")
        self.assertIn("+New summary.", diff)
        self.assertEqual(len(self._meta()[interview_service.STAGED_KEY]), 3)

    def test_the_staged_list_survives_the_next_sync_and_the_next_turn_adds_to_it(self):
        self._staging()
        d, cwd = self._synced()
        before = interview_service.copy_before_turn(d, cwd)
        (cwd / "trial" / "course-a.md").write_text("# A\n\nOne.\n", encoding="utf-8")
        interview_service.after_turn(d, cwd, before, "e1")
        interview_service.prepare_workdir(d, cwd)             # the next turn's sync
        before = interview_service.copy_before_turn(d, cwd)
        self.assertIn("One.", (cwd / "trial" / "course-a.md").read_text(encoding="utf-8"))
        (cwd / "trial" / "course-a.md").write_text("# A\n\nOne. Two.\n", encoding="utf-8")
        out = interview_service.after_turn(d, cwd, before, "e2")
        self.assertEqual((out["turn"], out["staged"]), (1, 1))
        meta = self._meta()
        self.assertEqual([t["entry"] for t in meta[interview_service.TURNS_KEY]], ["e1", "e2"])
        staged = meta[interview_service.STAGED_KEY][0]
        self.assertIn("+One. Two.", staged["diff"])
        self.assertIn("-", staged["diff"])                      # against the original, not against the last turn

    def test_a_turn_that_changed_nothing_records_no_turn_entry_and_clears_a_reverted_file(self):
        self._staging()
        d, cwd = self._synced()
        before = interview_service.copy_before_turn(d, cwd)
        (cwd / "trial" / "course-a.md").write_text("# A changed\n", encoding="utf-8")
        interview_service.after_turn(d, cwd, before, "e1")
        before = interview_service.copy_before_turn(d, cwd)
        (cwd / "trial" / "course-a.md").write_text("# A\n", encoding="utf-8")          # back to the original
        interview_service.after_turn(d, cwd, before, "e2")
        self.assertEqual(self._meta()[interview_service.STAGED_KEY], [])
        before = interview_service.copy_before_turn(d, cwd)
        interview_service.after_turn(d, cwd, before, "e3")                              # nothing changed
        self.assertEqual([t["entry"] for t in self._meta()[interview_service.TURNS_KEY]], ["e1", "e2"])

    def test_a_removal_and_a_stray_file_are_logged_but_nothing_outside_trial_counts(self):
        self._staging()
        d, cwd = self._synced()
        before = interview_service.copy_before_turn(d, cwd)
        (cwd / "trial" / "lessons" / "lesson-b.md").unlink()
        (cwd / "notes.md").write_text("left behind\n", encoding="utf-8")
        with self.assertLogs("earthlab.interview_service", level="WARNING") as logs:
            out = interview_service.after_turn(d, cwd, before, "e1")
        self.assertEqual(out["turn"], 1)
        self.assertTrue(any("removed lessons/lesson-b.md" in line for line in logs.output), logs.output)
        self.assertTrue(any("notes.md" in line for line in logs.output), logs.output)
        self.assertNotIn("notes.md", str(self._meta()[interview_service.STAGED_KEY]))

    def test_nothing_is_recorded_with_staging_off_and_recording_never_raises(self):
        d, cwd = self._synced()
        self.assertIsNone(interview_service.copy_before_turn(d, cwd))
        self.assertEqual(interview_service.after_turn(d, cwd, None, "e1"), {})
        self.assertNotIn(interview_service.TURNS_KEY, self._meta())
        self._staging()
        before = interview_service.copy_before_turn(d, cwd)
        with patch.object(interview_service, "_changes", side_effect=RuntimeError("boom")), \
                self.assertLogs("earthlab.interview_service", level="ERROR"):
            self.assertEqual(interview_service.after_turn(d, cwd, before, "e1"), {})

    def test_the_base_copy_sits_beside_the_folder_and_follows_trial_for_unstaged_files(self):
        self._staging()
        d, cwd = self._synced()
        base = cwd.parent / f"{cwd.name}.base"
        self.assertEqual((base / "course-a.md").read_text(encoding="utf-8"), "# A\n")
        (cwd / "trial" / "course-a.md").write_text("# staged\n", encoding="utf-8")
        (self.src / "lessons" / "lesson-b.md").write_text("# B edited\n", encoding="utf-8")
        interview_service.prepare_workdir(d, cwd)
        self.assertEqual((base / "course-a.md").read_text(encoding="utf-8"), "# A\n")             # staged: base kept
        self.assertEqual((base / "lessons" / "lesson-b.md").read_text(encoding="utf-8"), "# B edited\n")  # followed

    def test_a_file_core_cannot_remove_from_a_folder_the_agent_made_does_not_fail_the_sync(self):
        d, cwd = self._synced()
        (self.src / "_lesson-c.md").unlink()                 # trial/ drops it
        real_unlink = Path.unlink

        def refuse(path, *a, **kw):
            if path.name == "_lesson-c.md":
                raise PermissionError("not ours")
            return real_unlink(path, *a, **kw)
        with patch.object(Path, "unlink", refuse), self.assertLogs("earthlab.interview_service", level="WARNING"):
            out = interview_service.prepare_workdir(d, cwd)
        self.assertEqual((out["staged"], out["removed"]), (1, 0))
        self.assertTrue((cwd / "trial" / "_lesson-c.md").exists())

    def test_the_changes_endpoint_reads_what_was_recorded_for_the_steward_only(self):
        self._staging()
        self.api.force_authenticate(self.steward)
        self.assertEqual(self.api.get(self.url + "/changes").json(), {"staging": True, "staged": [], "turns": []})
        d, cwd = self._synced()
        before = interview_service.copy_before_turn(d, cwd)
        (cwd / "trial" / "course-a.md").write_text("# A\n\nHello.\n", encoding="utf-8")
        interview_service.after_turn(d, cwd, before, "e1")
        data = self.api.get(self.url + "/changes").json()
        self.assertEqual([(c["file"], c["status"]) for c in data["staged"]], [("course-a.md", "changed")])
        self.assertEqual(data["turns"][0]["entry"], "e1")
        self.assertEqual(self.api.get("/api/earthlab/interview-group/courses/other/interview/changes").json(),
                         {"staging": False, "staged": [], "turns": []})
        self.api.force_authenticate(self.outsider)
        self.assertEqual(self.api.get(self.url + "/changes").status_code, 404)

    # --- decisions as data (P5) and the guarded reset ---
    def _exchange(self, d, agent_said, author_said, reply_text):
        """An agent reply offering choices, the author's answer, and the new reply: three entries in order."""
        from atrium.models import DialogueEntry, DialogueRole
        DialogueEntry.objects.create(dialogue=d, role=DialogueRole.ASSISTANT, content=agent_said)
        DialogueEntry.objects.create(dialogue=d, role=DialogueRole.USER, content=author_said)
        return DialogueEntry.objects.create(dialogue=d, role=DialogueRole.ASSISTANT, content=reply_text)

    def test_a_button_answer_that_settles_something_is_recorded_with_who_and_which_files(self):
        self._staging()
        d, cwd = self._synced()
        reply = self._exchange(
            d, "Does this work?\n[choices: Accept draft and move on | edit: Edit summary | skip: Skip this for now]",
            "Accept draft and move on", "Done.\n[at: Modules]\n[settled: Course summary: a short one]")
        before = interview_service.copy_before_turn(d, cwd)
        (cwd / "trial" / "course-a.md").write_text("# A\n\nShort.\n", encoding="utf-8")
        interview_service.after_turn(d, cwd, before, reply.id, reply.content)
        decision = self._meta()[interview_service.DECISIONS_KEY][0]
        self.assertEqual(decision["entry"], str(reply.id))
        self.assertEqual((decision["how"], decision["said"]), ("button", "Accept draft and move on"))
        self.assertEqual(decision["settled"], [{"label": "Course summary", "text": "a short one"}])
        self.assertEqual(decision["files"], ["course-a.md"])
        self.assertEqual(decision["by"], str(self.steward.id))
        self.assertTrue(decision["at"])

    def test_a_skip_is_recorded_and_a_typed_answer_with_nothing_settled_is_not(self):
        self._staging()
        d, cwd = self._synced()
        skipped = self._exchange(d, "Next?\n[choices: Yes | skip: Skip this for now]", "Skip this for now.", "Skipped.")
        interview_service.after_turn(d, cwd, interview_service.copy_before_turn(d, cwd), skipped.id, skipped.content)
        typed = self._exchange(d, "Next?\n[choices: Yes]", "Make it shorter", "Here is a thought.")
        interview_service.after_turn(d, cwd, interview_service.copy_before_turn(d, cwd), typed.id, typed.content)
        decisions = self._meta()[interview_service.DECISIONS_KEY]
        self.assertEqual([(x["entry"], x["how"]) for x in decisions], [(str(skipped.id), "skip")])

    def test_a_typed_answer_that_settles_something_is_recorded_as_typed(self):
        self._staging()
        d, cwd = self._synced()
        reply = self._exchange(d, "Which name?\n[choices: Yes]", "Call it Foundations", "OK.\n[settled: Course title: Foundations]")
        interview_service.after_turn(d, cwd, interview_service.copy_before_turn(d, cwd), reply.id, reply.content)
        self.assertEqual(self._meta()[interview_service.DECISIONS_KEY][0]["how"], "typed")

    def test_decisions_are_kept_when_a_turn_is_recorded_again(self):
        self._staging()
        d, cwd = self._synced()
        first = self._exchange(d, "?\n[choices: Yes]", "Yes", "ok\n[settled: A: one]")
        interview_service.after_turn(d, cwd, interview_service.copy_before_turn(d, cwd), first.id, first.content)
        second = self._exchange(d, "?\n[choices: Yes]", "Yes", "ok\n[settled: B: two]")
        interview_service.after_turn(d, cwd, interview_service.copy_before_turn(d, cwd), second.id, second.content)
        self.assertEqual([x["settled"][0]["label"] for x in self._meta()[interview_service.DECISIONS_KEY]], ["A", "B"])

    def test_a_reset_refuses_while_changes_are_staged_unless_told_to_discard(self):
        self._staging()
        d, cwd = self._synced()
        interview_service.reset(self.course)                    # nothing staged: allowed
        self.assertIsNone(interview_service.get_dialogue(self.course))
        d = interview_service.ensure_dialogue(self.course, self.steward)
        self.assertIsNotNone(interview_service.get_dialogue(self.course))
        cwd = Path(self.tmp.name) / "wc"
        cwd.mkdir()
        interview_service.prepare_workdir(d, cwd)
        before = interview_service.copy_before_turn(d, cwd)
        (cwd / "trial" / "course-a.md").write_text("# A\n\nStaged.\n", encoding="utf-8")
        interview_service.after_turn(d, cwd, before, "e1")
        with self.assertRaises(interview_service.InterviewError) as ctx:
            interview_service.reset(self.course)
        self.assertIn("1 change(s) are staged", str(ctx.exception))
        self.assertIsNotNone(interview_service.get_dialogue(self.course))   # still there
        interview_service.reset(self.course, discard_staged=True)
        self.assertIsNone(interview_service.get_dialogue(self.course))
        self.assertTrue(Dialogue.objects.filter(pk=d.pk).exists())          # the old Dialogue is kept

    # --- the endpoint ---
    def test_the_steward_can_peek_and_open(self):
        self.api.force_authenticate(self.steward)
        r = self.api.get(self.url)
        self.assertEqual((r.status_code, r.json()), (200, {"enabled": True, "dialogue_id": None, "phase": None, "dialogue": None}))
        opened = self.api.post(self.url).json()
        self.assertTrue(opened["dialogue_id"])
        self.assertEqual(opened["dialogue"]["id"], opened["dialogue_id"])
        self.assertEqual(opened["dialogue"]["ai_provider"], "anthropic-claude-code")
        self.assertIsNone(opened["dialogue"]["initiative_id"])
        self.assertEqual(self.api.get(self.url).json()["dialogue_id"], opened["dialogue_id"])
        self.assertEqual(opened["phase"], "interview")

    def test_a_non_steward_gets_a_404(self):
        self.api.force_authenticate(self.outsider)
        self.assertEqual(self.api.get(self.url).status_code, 404)
        self.assertEqual(self.api.post(self.url).status_code, 404)

    def test_opening_a_course_that_is_not_named_is_a_409_with_a_reason(self):
        self.api.force_authenticate(self.steward)
        r = self.api.post("/api/earthlab/interview-group/courses/other/interview")
        self.assertEqual(r.status_code, 409)
        self.assertIn("not turned on", r.json()["detail"])

    # --- the phase (P1) ---
    def test_the_phase_is_none_until_opened_then_interview_and_the_author_can_go_either_way(self):
        self.assertIsNone(interview_service.get_phase(self.course))
        with self.assertRaises(interview_service.InterviewError):
            interview_service.set_phase(self.course, "prep")
        interview_service.ensure_dialogue(self.course, self.steward)
        self.assertEqual(interview_service.get_phase(self.course), "interview")
        interview_service.set_phase(self.course, "prep")
        self.assertEqual(interview_service.get_phase(self.course), "prep")
        interview_service.set_phase(self.course, "interview")
        self.assertEqual(interview_service.get_phase(self.course), "interview")
        with self.assertRaises(interview_service.InterviewError):
            interview_service.set_phase(self.course, "published")

    def test_the_phase_endpoint_sets_it_and_a_reset_starts_over_in_phase_one(self):
        self.api.force_authenticate(self.steward)
        url = self.url + "/phase"
        self.assertEqual(self.api.post(url, {"phase": "prep"}, format="json").status_code, 409)  # not started
        self.api.post(self.url)
        r = self.api.post(url, {"phase": "prep"}, format="json")
        self.assertEqual((r.status_code, r.json()["phase"]), (200, "prep"))
        self.assertEqual(self.api.get(self.url).json()["phase"], "prep")
        self.assertEqual(self.api.post(url, {"phase": "nonsense"}, format="json").status_code, 409)
        self.assertEqual(self.api.post(url, {}, format="json").status_code, 409)
        # A reset soft-deletes the Relationship (the old Dialogue is kept): the next interview starts in Phase 1.
        rel = interview_service._relationship_for_course(self.course)
        rel.deleted_at = timezone.now()
        rel.save()
        self.assertIsNone(self.api.get(self.url).json()["phase"])
        self.assertEqual(self.api.post(self.url).json()["phase"], "interview")

    def test_the_phase_endpoint_is_for_the_steward_and_off_for_a_course_not_named(self):
        self.api.force_authenticate(self.outsider)
        self.assertEqual(self.api.post(self.url + "/phase", {"phase": "prep"}, format="json").status_code, 404)
        self.api.force_authenticate(self.steward)
        r = self.api.post("/api/earthlab/interview-group/courses/other/interview/phase", {"phase": "prep"}, format="json")
        self.assertEqual(r.status_code, 409)

    # --- the turn's log line (P3a) ---
    def test_each_turn_logs_the_digest_of_the_record_it_read(self):
        import hashlib
        d = interview_service.ensure_dialogue(self.course, self.steward)
        digest = hashlib.sha256(b"the record\n").hexdigest()[:12]
        with tempfile.TemporaryDirectory() as cwd, self.assertLogs("earthlab.interview_service", level="INFO") as logs:
            interview_service.prepare_workdir(d, cwd)
        self.assertTrue(any(f"record {digest}" in line for line in logs.output), logs.output)

    # --- the outline (the Readiness pane's view of the folder) ---
    def _write_outline_files(self):
        (self.src / "course-a.md").write_text(
            "# The A Course\n\n## Description\nAbout A.\n\n## Modules\n1. `m-one` - First\n2. Second, not yet drafted\n",
            encoding="utf-8")
        (self.src / "module-m-one.md").write_text(
            "# First Module\n\n## Description\nD.\n\n## Lessons\n1. `lesson-b` - B\n", encoding="utf-8")
        (self.src / "module-stray.md").write_text("# Stray Module\n\n## Description\nD.\n", encoding="utf-8")

    def test_the_outline_shows_listed_unplaced_and_set_aside_pieces(self):
        self._write_outline_files()
        tree = interview_service.outline(self.course)
        self.assertEqual(tree["course"]["title"], "The A Course")
        self.assertEqual(
            [(m["title"], m["state"], [l["title"] for l in m["lessons"]]) for m in tree["modules"]],
            [("First Module", "drafted", ["B"]), ("Second, not yet drafted", "named", [])])
        self.assertEqual([(u["kind"], u["title"]) for u in tree["unplaced"]], [("module", "Stray Module")])
        self.assertEqual([s["title"] for s in tree["set_aside"]], ["C"])

    def test_the_outline_endpoint_is_for_the_steward_and_off_for_a_course_not_named(self):
        self._write_outline_files()
        self.api.force_authenticate(self.steward)
        r = self.api.get(self.url + "/outline")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["enabled"])
        self.assertEqual(r.json()["course"]["title"], "The A Course")
        self.assertEqual(self.api.get("/api/earthlab/interview-group/courses/other/interview/outline").json(), {"enabled": False})
        self.api.force_authenticate(self.outsider)
        self.assertEqual(self.api.get(self.url + "/outline").status_code, 404)
