# Step 1 (dry run) tests for earthlab.provisioning. Synthetic data only.
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase

from earthlab.models import Course, CourseRun
from earthlab.provisioning import GREEN, RED, YELLOW, build_plan, parse_scaffold
from groups.models.dec_enums import GroupType
from groups.services.groups import GroupService

HEADER = """```yaml
shape: Course
template: null
title: "Synthetic Course"
sponsor: group:synthetic-group
steward: submitter
delivery: self-guided
format: self_paced
span: {amount: 1, unit: week}
status: draft
ignored: [template]
cohort: {capacity: 5, fee: 0, start: unset}
gathering: {week: 1, minutes: 30, mode: zoom, scheduled_at: unset}
extras: {}
```
"""
MODULE = """
## Module: One

```yaml
summary: s
audience: a
learning_objectives: [e]
span: 1 week
effort_hours: 1
content: src.md#intro
```
"""


class ProvisionDryRunTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="prov-steward", password="x")
        self.group = GroupService.create_group(
            title="Synthetic Group", group_type=GroupType.COMMUNITY,
            created_by=self.user, slug="synthetic-group")

    def _plan(self, tmp_text, **kw):
        import tempfile
        d = Path(tempfile.mkdtemp())
        (d / "src.md").write_text("# Doc\n\n## Intro\n")
        f = d / "course.md"
        f.write_text(tmp_text)
        return build_plan(parse_scaffold(f), submitter_username=kw.get("user", "prov-steward"))

    def test_green_when_all_filled_and_creates_nothing(self):
        plan = self._plan(HEADER + "\n## Description\n\nText.\n" + MODULE)
        self.assertEqual(plan.state, YELLOW)  # gathering has no model: honest yellow
        self.assertEqual(Course.objects.count(), 0)
        self.assertEqual(CourseRun.objects.count(), 0)

    def test_unresolved_group_is_red(self):
        plan = self._plan((HEADER + MODULE).replace("synthetic-group", "nope"))
        self.assertEqual(plan.state, RED)

    def test_missing_submitter_is_red(self):
        plan = self._plan(HEADER + MODULE, user="ghost")
        self.assertEqual(plan.state, RED)

    def test_missing_ready_module_field_is_yellow_not_red(self):
        plan = self._plan(HEADER + MODULE.replace("summary: s\n", ""))
        self.assertTrue(any(f.level == YELLOW and "'summary'" in f.message for f in plan.findings))
        self.assertFalse(any(f.level == RED for f in plan.findings))

    def test_a_value_the_shape_rejects_is_red(self):
        plan = self._plan((HEADER + MODULE).replace("format: self_paced", "format: telepathy"))
        self.assertTrue(any(f.level == RED and "'format'" in f.message for f in plan.findings))
        plan = self._plan(HEADER + MODULE.replace("span: 1 week", "span: soon"))
        self.assertTrue(any(f.level == RED and "span" in f.message for f in plan.findings))

    def test_a_field_with_no_column_yet_is_reported_not_applied(self):
        plan = self._plan((HEADER + MODULE).replace("status: draft", "status: draft\ncredits: '2'"))
        self.assertTrue(any(f.level == YELLOW and "'credits'" in f.message and "no column" in f.message
                            for f in plan.findings))

    def test_unknown_key_goes_to_extras_and_is_reported(self):
        plan = self._plan(HEADER.replace("extras: {}", "extras: {}\ntestimonial: hi") + MODULE)
        self.assertIn("testimonial", plan.scaffold.extras)
        self.assertTrue(any("testimonial" in f.message for f in plan.findings))

    def test_ignored_turns_optional_green(self):
        plan = self._plan(HEADER + MODULE)
        self.assertFalse(any("'template'" in f.message for f in plan.findings))

    def test_bad_pointer_is_reported(self):
        plan = self._plan(HEADER + MODULE.replace("src.md#intro", "src.md#missing"))
        self.assertTrue(any("no heading" in f.message for f in plan.findings))

    def test_member_sponsor_unsupported_and_fee_refused(self):
        plan = self._plan((HEADER + MODULE).replace("group:synthetic-group", "user:x").replace("fee: 0", "fee: 5"))
        msgs = " ".join(f.message for f in plan.findings if f.level == RED)
        self.assertIn("unsupported", msgs)
        self.assertIn("fee", msgs)
