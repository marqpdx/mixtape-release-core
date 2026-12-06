# The drift guard: Contour Shape == binding == model == API == scaffold.
# Runs on core's pinned copies of the Contour drafts (earthlab/contour_shapes/, PINS.json) because
# core's CI cannot see Puddlejump. Synthetic data only.
import hashlib
import json
import re
import unittest
from pathlib import Path

import jsonschema
import yaml

from earthlab.binding import api_keys, load_binding, model_fields, scaffold_key
from earthlab.choices import DeliveryType, DifficultyLevel
from earthlab.models import Course, Module
from earthlab.provisioning import course_to_scaffold_text
from earthlab.tests.test_course_surface_api import _SurfaceBase

FIX = Path(__file__).resolve().parents[1] / "contour_shapes"   # core's pinned copies
SIBLING = Path(__file__).resolve().parents[4] / "puddlejump"   # release/puddlejump, absent in CI

# Keys the scaffold header carries that are not Course Shape fields.
ENVELOPE_KEYS = {"shape", "template", "sponsor", "steward", "status", "ignored", "extras"}
RUN_KEYS = {"delivery", "cohort", "gathering"}   # course_run / gathering Shapes come next


def _yaml(name):
    return yaml.safe_load((FIX / name).read_text(encoding="utf-8"))


def _json(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def _shape(entity):
    return _yaml(f"education/{entity}.shape.yaml")


class FixtureHonestyTests(unittest.TestCase):
    def test_fixtures_match_their_pins(self):
        for name, pin in _json("PINS.json")["files"].items():
            digest = hashlib.sha256((FIX / name).read_bytes()).hexdigest()
            self.assertEqual(digest, pin["sha256"], f"{name} changed without sync_contour.py")

    def test_fixtures_match_contour_when_it_is_checked_out(self):
        if not SIBLING.exists():
            self.skipTest("puddlejump not checked out beside core")
        for name, pin in _json("PINS.json")["files"].items():
            source = SIBLING / pin["source"]
            if source.exists():
                self.assertEqual(
                    hashlib.sha256(source.read_bytes()).hexdigest(), pin["sha256"],
                    f"Contour moved on: {pin['source']} differs from core's copy. Run contour_shapes/sync_contour.py",
                )


class ShapeInternalConsistencyTests(unittest.TestCase):
    def test_field_set_rule_and_schema_agree_with_the_shape(self):
        for entity in ("course", "module"):
            shape = _shape(entity)
            defs = set(shape["field_definitions"])
            required, ready, optional = set(shape["required_fields"]), set(shape["ready_fields"]), set(shape["optional_fields"])
            self.assertLessEqual(required | ready, defs)
            self.assertEqual(optional | required, defs, "optional_fields must list every non-required field")
            self.assertFalse(optional & required)
            self.assertLessEqual(set(shape["field_labels"]), defs)
            schema = _json(f"education/{entity}.schema.json")
            self.assertEqual(set(schema["properties"]), defs, f"{entity} schema drifted from its Shape")
            self.assertEqual(set(schema["required"]), required)


class BindingCoversTheShapeTests(unittest.TestCase):
    def test_every_shape_field_is_bound_or_pending_exactly_once(self):
        binding = load_binding()
        for entity in ("course", "module"):
            b = binding[entity]
            shape_fields = set(_shape(entity)["field_definitions"])
            bound, pending = set(b["bound"]), set(b["pending"])
            self.assertFalse(bound & pending, f"{entity}: in both bound and pending: {bound & pending}")
            self.assertEqual(
                bound | pending, shape_fields,
                f"{entity}: unbound Shape fields: {shape_fields - bound - pending}; stale binding: {(bound | pending) - shape_fields}")
            for field, reason in b["pending"].items():
                self.assertTrue(str(reason).strip(), f"{entity}.{field}: a pending field needs a reason")
            for scope in ("model", "api"):
                for field, reason in b["internal"][scope].items():
                    self.assertTrue(str(reason).strip(), f"{entity}.{field}: an internal field needs a reason")

    def test_envelope_names_exist_in_the_envelope_schema(self):
        envelope = _json("shared/composition_envelope.schema.json")["properties"]
        for entity in ("course", "module"):
            for field in load_binding()[entity]["envelope"]:
                self.assertIn(field, envelope)


class ModelAndApiMatchTheBindingTests(_SurfaceBase):
    def test_every_model_field_is_accounted_for(self):
        for entity, model in (("course", Course), ("module", Module)):
            actual = {f.name for f in model._meta.concrete_fields}
            self.assertEqual(
                actual, model_fields(entity),
                f"{entity}: not in the binding: {actual - model_fields(entity)}; "
                f"binding names fields the model lacks: {model_fields(entity) - actual}")

    def test_every_api_key_is_accounted_for(self):
        course = self._make("Drift Course")
        self.assertEqual(set(course), api_keys("course") - {None}, "course API keys and the binding disagree")
        module = self.client.post(f"{self.base}/{course['slug']}/modules", {"title": "M"}, format="json").json()
        self.assertEqual(set(module), api_keys("module") - {None}, "module API keys and the binding disagree")

    def test_shape_enums_equal_the_model_choices(self):
        shape = _shape("course")["field_definitions"]
        self.assertEqual(set(shape["format"]["enum"]), {v for v, _ in DeliveryType.choices})
        self.assertEqual(set(shape["difficulty_level"]["enum"]), {v for v, _ in DifficultyLevel.choices})


class ScaffoldMatchesTheShapeTests(unittest.TestCase):
    """Course One (courses/mindful-brilliance/the-craft-of-knowledge-course-one-foundations/…-scaffold.md) is the test case: it must read as the Shape says."""

    @staticmethod
    def _blocks():
        text = (FIX / "examples" / "course-one-scaffold.md").read_text(encoding="utf-8")
        header = yaml.safe_load(re.search(r"```yaml\n(.*?)```", text, re.S).group(1))
        modules = []
        for title, body in re.findall(r"## Module: (.*?)\n.*?```yaml\n(.*?)```", text, re.S):
            data = yaml.safe_load(body)
            data["title"] = title.split(" — ")[0].strip()
            amount, unit = data["span"].split()          # text rendering of {amount, unit}
            data["span"] = {"amount": float(amount), "unit": unit.rstrip("s")}
            modules.append(data)
        return header, modules

    def test_header_keys_are_shape_envelope_or_run_level(self):
        header, _ = self._blocks()
        known = set(_shape("course")["field_definitions"]) | ENVELOPE_KEYS | RUN_KEYS
        self.assertEqual(set(header) - known, set(), "scaffold header has keys no Shape or envelope defines")

    def test_course_and_modules_validate_and_effort_derives(self):
        header, modules = self._blocks()
        record = {k: v for k, v in header.items() if k not in ENVELOPE_KEYS | RUN_KEYS}
        jsonschema.validate(record, _json("education/course.schema.json"))
        for module in modules:
            jsonschema.validate(module, _json("education/module.schema.json"))
        derived = sum(m["effort_hours"] for m in modules) / header["span"]["amount"]
        self.assertEqual(derived, header["estimated_effort_hours_per_week"])


class RoundTripTests(_SurfaceBase):
    """record -> scaffold -> parse must carry every bound field, and the plan must not be red."""

    def _full_course(self):
        from decimal import Decimal
        from django.contrib.contenttypes.models import ContentType
        from groups.models import Group
        group = Group.objects.get(slug="surface-group")
        course = Course.objects.create(
            title="Round Trip", body="Long form.", summary="One line.",
            learning_objectives=["Likely able to x."], delivery_type="hybrid",
            difficulty_level="beginner", estimated_duration=555,
            sponsor_content_type=ContentType.objects.get_for_model(Group), sponsor_object_id=group.id)
        Module.objects.create(
            course=course, title="First", order_index=1, summary="s", audience="a",
            expectations=["Likely able to y."], span="1 week", effort_hours=Decimal("2.5"),
            content_pointer="doc.md#one")
        return group, course

    def test_every_bound_key_is_exported_and_parses_back(self):
        from earthlab.provisioning import build_plan, parse_scaffold_text
        group, course = self._full_course()
        text = course_to_scaffold_text(course, group)
        scaffold = parse_scaffold_text(text, Path("/nonexistent/round-trip.md"))
        header = scaffold.header
        for field_name, spec in load_binding()["course"]["bound"].items():
            if field_name not in ("title", "description"):
                self.assertIn(spec["scaffold"], header, f"export dropped course.{field_name}")
        self.assertEqual(header["estimated_total_course_hours"], 9.25)      # 555 minutes
        self.assertEqual(header["format"], "hybrid")
        self.assertEqual(scaffold.description, "Long form.")
        module = scaffold.modules[0]
        for field_name, spec in load_binding()["module"]["bound"].items():
            if field_name != "title":
                self.assertIn(spec["scaffold"], module.fields, f"export dropped module.{field_name}")
        self.assertEqual(module.fields["learning_objectives"], ["Likely able to y."])
        self.assertEqual(module.fields["id"], str(Module.objects.get(course=course).id))
        self.assertEqual(scaffold.parse_findings, [])
        plan = build_plan(scaffold, submitter_username=self.user.username, record_exists_ok=True)
        self.assertFalse([f for f in plan.findings if f.level == "red"], plan.findings)
        self.assertFalse([f for f in plan.findings if "unknown key" in f.message], plan.findings)


class CourseOneIsTheTestCaseTests(_SurfaceBase):
    """courses/mindful-brilliance/the-craft-of-knowledge-course-one-foundations/…-scaffold.md, read by the real parser and planner."""

    def test_course_one_plans_without_red_or_unknown_keys(self):
        from earthlab.provisioning import build_plan, parse_scaffold_text
        from groups.services.groups import GroupService
        from groups.models.dec_enums import GroupType
        GroupService.create_group(title="Mindful", group_type=GroupType.COMMUNITY,
                                  created_by=self.user, slug="mindful-brilliance")
        path = FIX / "examples" / "course-one-scaffold.md"
        scaffold = parse_scaffold_text(path.read_text(encoding="utf-8"), path)
        plan = build_plan(scaffold, submitter_username=self.user.username)
        self.assertFalse([f for f in plan.findings if f.level == "red"], plan.findings)
        self.assertFalse([f for f in plan.findings if "unknown key" in f.message], plan.findings)
        self.assertEqual(len(scaffold.modules), 4)
