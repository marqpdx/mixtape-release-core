# The lean bundle: one Course file, Module files and Lesson files, read by earthlab/lean_bundle.py
# and imported through the same plan/apply as the YAML scaffold. Synthetic data only, plus one
# read-only check against Puddlejump's trial files when that checkout is beside this one.
from pathlib import Path
from unittest import skipUnless

from django.test import SimpleTestCase

from earthlab.lean_bundle import parse_bundle, read_bundle_dir
from earthlab.models import Course, Lesson, Module
from earthlab.tests.test_course_surface_api import _SurfaceBase

COURSE = """---
title: "Gardening Basics"
id: gardening
class: note
---

# Gardening Basics

> **Headnote (2026-12-09):** a note about this file, never content.

## Course Overview

### Description

Learn to grow things.

### Audience

Anyone with a window.

### Learning Objectives

* Sow a seed
* Water it

## Modules

1. `soil` — Soil
2. Light: Not drafted yet
"""

MODULE = """---
title: "Soil"
id: soil
---

# Soil

## Description

What soil is.

## Lessons

1. `dirt` — Dirt
2. `compost` — Compost

## Outcome

You can tell loam from clay.
"""

DIRT = "---\ntitle: Dirt\nid: dirt\n---\n\n# Dirt\n\n> **Headnote (2026-12-09):** not content.\n\nDirt is **everywhere**.\n\n## Look closer\n\n- sand\n- silt\n"
COMPOST = "---\nid: compost\n---\n\n# Compost\n\nRot, on purpose.\n"


def files(**over):
    base = {"course-gardening.md": COURSE, "module-soil.md": MODULE,
            "lesson-dirt.md": DIRT, "lesson-compost.md": COMPOST}
    base.update(over)
    return {k: v for k, v in base.items() if v is not None}


def parse(f=None):
    return parse_bundle(f or files(), course_keys={"audience", "learning_objectives", "summary"},
                        module_keys={"summary", "audience", "learning_objectives"})


def reds(bundle):
    return [m for lvl, _, m in bundle.findings if lvl == "red"]


class ReaderTests(SimpleTestCase):
    def test_reads_the_tree_in_list_order(self):
        b = parse()
        self.assertEqual(reds(b), [])
        c = b.course
        self.assertEqual(c.title, "Gardening Basics")
        self.assertEqual(c.description, "Learn to grow things.")
        self.assertEqual(c.fields["audience"], "Anyone with a window.")
        self.assertEqual(c.fields["learning_objectives"], ["Sow a seed", "Water it"])
        self.assertEqual([m.ref for m in c.modules], ["soil"])
        soil = c.modules[0]
        self.assertEqual(soil.fields["summary"], "What soil is.")
        self.assertEqual(soil.fields["learning_objectives"], ["You can tell loam from clay."])
        self.assertEqual([(l.position, l.ref) for l in soil.lessons], [(1, "dirt"), (2, "compost")])

    def test_a_named_module_without_an_id_is_reported_not_imported(self):
        b = parse()
        self.assertEqual(b.course.undrafted, ["Light: Not drafted yet"])
        self.assertTrue(any("Light: Not drafted yet" in m for _, _, m in b.findings))

    def test_headnotes_are_never_content(self):
        b = parse()
        body = b.course.modules[0].lessons[0].markdown
        self.assertNotIn("Headnote", body)
        self.assertNotIn("Headnote", b.course.description)
        self.assertIn("Dirt is **everywhere**.", body)
        self.assertIn("## Look closer", body)          # headings inside a lesson stay

    def test_the_heading_is_the_title_and_a_missing_id_comes_from_the_filename(self):
        b = parse(files(**{"lesson-compost.md": "# Compost\n\nRot.\n"}))
        self.assertEqual(reds(b), [])
        self.assertTrue(any("no `id:`" in m for _, _, m in b.findings))
        self.assertEqual(b.course.modules[0].lessons[1].ref, "compost")

    def test_a_listed_lesson_with_no_file_is_red(self):
        b = parse(files(**{"lesson-compost.md": None}))
        self.assertTrue(any("`compost`" in m for m in reds(b)))

    def test_a_lesson_in_two_modules_is_red(self):
        other = MODULE.replace("id: soil", "id: dark").replace("title: \"Soil\"", "title: \"Dark\"").replace("# Soil", "# Dark")
        c = COURSE + "3. `dark` — Dark\n"
        b = parse(files(**{"course-gardening.md": c, "module-dark.md": other}))
        self.assertTrue(any("already in module" in m for m in reds(b)))

    def test_an_unlisted_file_is_a_yellow_not_imported(self):
        extra = "---\nid: stray\n---\n\n# Stray\n\nText.\n"
        b = parse(files(**{"lesson-stray.md": extra}))
        self.assertTrue(any("`stray` is not listed" in m for lvl, _, m in b.findings if lvl == "yellow"))

    def test_no_course_file_is_red(self):
        self.assertTrue(any("no course file" in m for m in reds(parse(files(**{"course-gardening.md": None})))))

    def test_prose_wins_over_front_matter_and_says_so(self):
        c = COURSE.replace("class: note", "class: note\naudience: Somebody else")
        b = parse(files(**{"course-gardening.md": c}))
        self.assertEqual(b.course.fields["audience"], "Anyone with a window.")
        self.assertTrue(any("they differ" in m for _, _, m in b.findings))

    def test_front_matter_fields_the_interview_writes_are_carried(self):
        m = MODULE.replace("id: soil", "id: soil\nspan: 1 week\neffort_hours: 2")
        b = parse_bundle(files(**{"module-soil.md": m}), course_keys=set(),
                         module_keys={"summary", "span", "effort_hours"})
        self.assertEqual(b.course.modules[0].fields["span"], "1 week")
        self.assertEqual(b.course.modules[0].fields["effort_hours"], 2)

    def test_an_unknown_section_is_reported(self):
        b = parse(files(**{"module-soil.md": MODULE + "\n## Trivia\n\nHmm.\n"}))
        self.assertTrue(any("'trivia'" in m for _, _, m in b.findings))


class LinkingAndReportingTests(SimpleTestCase):
    """D0 (the Course interview build plan): what the interview needed the reader to do."""

    def messages(self, b, level):
        return [m for lvl, _, m in b.findings if lvl == level]

    def test_a_file_with_a_leading_underscore_is_ignored_and_named(self):
        b = parse(files(**{"_lesson-dirt.md": DIRT.replace("id: dirt", "id: dirt-old")}))
        self.assertEqual(reds(b), [])
        self.assertTrue(any("_lesson-dirt.md" == w and "deprecated" in m for _, w, m in b.findings))
        self.assertEqual([l.ref for l in b.course.modules[0].lessons], ["dirt", "compost"])

    def test_a_folder_with_a_leading_underscore_is_ignored_too(self):
        b = parse(files(**{"_old/lesson-dirt.md": DIRT}))
        self.assertEqual(reds(b), [])           # not a second `dirt`
        self.assertTrue(any("_old/lesson-dirt.md" == w for _, w, _m in b.findings))

    def test_a_file_in_a_child_folder_is_read(self):
        f = files(**{"lesson-dirt.md": None, "lessons/lesson-dirt.md": DIRT})
        b = parse(f)
        self.assertEqual(reds(b), [])
        self.assertEqual(b.course.modules[0].lessons[0].file, "lessons/lesson-dirt.md")

    def test_read_bundle_dir_scans_children_and_skips_dot_folders(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "lessons").mkdir()
            (root / ".hidden").mkdir()
            (root / "course-a.md").write_text("# A\n", encoding="utf-8")
            (root / "lessons" / "lesson-b.md").write_text("# B\n", encoding="utf-8")
            (root / "_lesson-c.md").write_text("# C\n", encoding="utf-8")
            (root / ".hidden" / "lesson-d.md").write_text("# D\n", encoding="utf-8")
            self.assertEqual(sorted(read_bundle_dir(root)), ["_lesson-c.md", "course-a.md", "lessons/lesson-b.md"])

    def test_a_list_line_can_point_by_file_name(self):
        m = MODULE.replace("1. `dirt` — Dirt", "1. `lesson-dirt.md` — Dirt")
        b = parse(files(**{"module-soil.md": m}))
        self.assertEqual(reds(b), [])
        self.assertEqual([l.ref for l in b.course.modules[0].lessons], ["dirt", "compost"])
        self.assertTrue(any("linked to lesson-dirt.md by file name" in x for x in self.messages(b, "green")))

    def test_a_list_line_can_point_by_heading_and_a_file_with_no_front_matter_is_found(self):
        loose = "# Dancing Backwards\n\nText.\n"
        m = MODULE.replace("1. `dirt` — Dirt", "1. Dancing Backwards")
        b = parse(files(**{"module-soil.md": m, "knowledge-discernment.md": loose}))
        self.assertEqual(reds(b), [])
        self.assertEqual(b.course.modules[0].lessons[0].ref, "knowledge-discernment")
        self.assertTrue(any("by heading" in x for x in self.messages(b, "green")))

    def test_a_heading_that_matches_two_files_is_a_yellow_not_a_guess(self):
        a = "# Dirt\n\nOne.\n"
        m = MODULE.replace("1. `dirt` — Dirt", "1. Dirt").replace("lesson-dirt", "x")
        b = parse(files(**{"module-soil.md": m, "lesson-dirt.md": None, "lesson-a.md": a, "lesson-b.md": a}))
        self.assertTrue(any("could match more than one lesson file by heading" in x for x in self.messages(b, "yellow")))
        self.assertEqual([l.ref for l in b.course.modules[0].lessons], ["compost"])

    def test_a_backticked_pointer_that_finds_nothing_is_still_red(self):
        m = MODULE.replace("`compost`", "`nowhere`")
        self.assertTrue(any("`nowhere`" in x for x in reds(parse(files(**{"module-soil.md": m})))))

    def test_a_list_line_the_reader_cannot_read_is_reported(self):
        c = COURSE + "3, Fruit, not yet written\n"
        b = parse(files(**{"course-gardening.md": c}))
        self.assertTrue(any("could not read the line '3, Fruit, not yet written'" in x for x in self.messages(b, "yellow")))

    def test_a_line_indented_under_an_item_continues_it(self):
        c = COURSE.replace("1. `soil` — Soil\n", "1. `soil` — Soil\n   and more about soil\n")
        b = parse(files(**{"course-gardening.md": c}))
        self.assertFalse(any("could not read" in x for x in self.messages(b, "yellow")))

    def test_an_unknown_front_matter_key_is_kept_not_applied_but_bookkeeping_is_silent(self):
        c = COURSE.replace("class: note", "class: note\nformat_description: runs weekly\nlibrary: x/")
        b = parse(files(**{"course-gardening.md": c}))
        said = self.messages(b, "yellow")
        self.assertTrue(any("'format_description' is kept in the file but not applied" in x for x in said))
        self.assertFalse(any("'class'" in x or "'library'" in x for x in said))


class ImportBundleTests(_SurfaceBase):
    def setUp(self):
        super().setUp()
        self.url = f"{self.base}/import"

    def _post(self, f=None, apply=False):
        return self.client.post(self.url, {"files": f or files(), "apply": apply}, format="json")

    def test_preview_writes_nothing_and_the_gaps_are_the_interview(self):
        r = self._post()
        self.assertEqual(r.status_code, 200, r.json())
        data = r.json()
        self.assertEqual(data["state"], "yellow", data["findings"])
        self.assertEqual((Course.objects.count(), Module.objects.count(), Lesson.objects.count()), (0, 0, 0))
        said = " ".join(f["message"] for f in data["findings"])
        self.assertIn("optional 'summary' is empty", said)          # the course summary, still to be asked
        self.assertIn("has no column yet", said)                    # the course audience
        self.assertTrue(any("Lesson 1.2: Compost" in c for c in data["creates"]))

    def test_apply_creates_course_module_and_lessons(self):
        r = self._post(apply=True)
        self.assertEqual(r.status_code, 201, r.json())
        self.assertEqual((r.json()["modules_created"], r.json()["lessons_created"]), (1, 2))
        course = Course.objects.get()
        self.assertEqual(course.status, "draft")
        self.assertEqual(course.title, "Gardening Basics")
        self.assertEqual(course.body, "Learn to grow things.")
        self.assertEqual(course.learning_objectives, ["Sow a seed", "Water it"])
        self.assertEqual(course.author.username, "surf-steward")
        module = course.modules.get()
        self.assertEqual(module.summary, "What soil is.")
        self.assertEqual(module.expectations, ["You can tell loam from clay."])
        lessons = list(module.lessons.order_by("module_order"))
        self.assertEqual([(l.slug, l.module_order, l.title) for l in lessons], [("dirt", 1, "Dirt"), ("compost", 2, "Compost")])
        self.assertEqual(lessons[0].status, "published")
        self.assertIn("Dirt is **everywhere**.", lessons[0].body)
        self.assertEqual(lessons[0].tiptap_json["type"], "doc")
        self.assertEqual(lessons[0].sponsor_object_id, self.group.id)

    def test_reimport_after_the_api_delete_works_and_sets_the_old_lessons_aside(self):
        self.assertEqual(self._post(apply=True).status_code, 201)
        self.assertEqual(self._post(apply=True).status_code, 409)
        self.assertEqual(self.client.delete(f"{self.base}/{Course.objects.get().slug}").status_code, 204)
        # the delete is soft: the old course's lessons are still there until the reimport
        self.assertEqual(self._post().json()["state"], "yellow")        # preview: not red on their account
        self.assertEqual(self._post(apply=True).status_code, 201)
        live = Lesson.objects.filter(deleted_at__isnull=True)
        self.assertEqual(sorted(live.values_list("slug", flat=True)), ["compost", "dirt"])
        self.assertEqual(Lesson.objects.filter(deleted_at__isnull=False).count(), 2)
        self.assertEqual(live.first().module.course.deleted_at, None)

    def test_a_module_gets_the_same_id_when_the_same_files_are_imported_again(self):
        self.assertEqual(self._post(apply=True).status_code, 201)
        first = Module.objects.get().id
        self.assertEqual(self.client.delete(f"{self.base}/{Course.objects.get().slug}").status_code, 204)
        Module.objects.all().delete()          # the old rows gone (the soft delete leaves them)
        Lesson.objects.all().delete()
        self.assertEqual(self._post(apply=True).status_code, 201)
        self.assertEqual(Module.objects.get().id, first)

    def test_a_missing_lesson_file_is_red_and_refused(self):
        r = self._post(files(**{"lesson-compost.md": None}), apply=True)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["state"], "red")
        self.assertEqual(Course.objects.count(), 0)

    def test_a_lesson_slug_taken_by_another_course_is_red(self):
        self.assertEqual(self._post(apply=True).status_code, 201)
        other = COURSE.replace("Gardening Basics", "Gardening Two").replace("id: gardening", "id: gardening-two")
        r = self._post(files(**{"course-gardening.md": other}))
        self.assertEqual(r.json()["state"], "red")
        self.assertTrue(any("already exists for this sponsor" in f["message"] for f in r.json()["findings"]))

    def test_files_must_be_text_by_name(self):
        self.assertEqual(self.client.post(self.url, {"files": {"a.md": 3}}, format="json").status_code, 400)
        self.assertEqual(self.client.post(self.url, {"files": {}}, format="json").status_code, 400)


TRIAL = (Path(__file__).resolve().parents[4] / "puddlejump" / "courses" / "mindful-brilliance"
         / "the-craft-of-knowledge-course-one-foundations" / "trial")


@skipUnless(TRIAL.is_dir(), "Puddlejump trial files are not beside this checkout")
class TrialFilesTests(_SurfaceBase):
    def test_the_trial_files_preview_without_red(self):
        r = self.client.post(f"{self.base}/import", {"files": read_bundle_dir(TRIAL), "apply": False}, format="json")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertNotEqual(data["state"], "red", data["findings"])
        # The `_`-deprecated lessons (the CTO's rule) are named as ignored, not imported.
        ignored = [f for f in data["findings"] if "deprecated" in f["message"]]
        self.assertGreaterEqual(len(ignored), 5, data["findings"])
        self.assertFalse(any("Lesson" in c and "restaurant" in c.lower() for c in data["creates"]), data["creates"])
        self.assertEqual(Course.objects.count(), 0)
