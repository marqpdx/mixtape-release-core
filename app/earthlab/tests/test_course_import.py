# Import (apply) of a scaffold: the plan, the records, delete-and-reimport. Synthetic group;
# the scaffold is core's pinned copy of Course One (courses/mindful-brilliance/the-craft-of-knowledge-course-one-foundations/…-scaffold.md).
from pathlib import Path

from earthlab.models import Course, Module
from earthlab.provisioning import parse_scaffold_text
from earthlab.tests.test_course_surface_api import _SurfaceBase

COURSE_ONE = (Path(__file__).resolve().parents[1] / "contour_shapes" / "examples" / "course-one-scaffold.md")


def _text(group="surface-group"):
    return COURSE_ONE.read_text(encoding="utf-8").replace("group:mindful-brilliance", f"group:{group}")


class ImportCourseTests(_SurfaceBase):
    def setUp(self):
        super().setUp()
        self.url = f"{self.base}/import"

    def _post(self, text, apply=False):
        return self.client.post(self.url, {"markdown": text, "apply": apply}, format="json")

    def test_preview_writes_nothing_and_is_not_red(self):
        r = self._post(_text())
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertNotEqual(data["state"], "red", data["findings"])
        self.assertEqual(Course.objects.count(), 0)
        self.assertEqual(Module.objects.count(), 0)
        self.assertTrue(all("field" in f for f in data["findings"]))

    def test_apply_creates_the_course_and_four_modules(self):
        r = self._post(_text(), apply=True)
        self.assertEqual(r.status_code, 201, r.json())
        course = Course.objects.get()
        self.assertEqual(course.status, "draft")
        self.assertEqual(course.delivery_type, "hybrid")
        self.assertEqual(course.estimated_duration, 555)          # 9.25 hours, stored as minutes
        self.assertEqual(len(course.learning_objectives), 4)
        self.assertEqual(course.ignored, ["template"])
        self.assertIn("Learn to recognize", course.body)
        self.assertEqual(course.author.username, "surf-steward")
        modules = list(course.modules.order_by("order_index"))
        self.assertEqual([m.title.split(" — ")[0] for m in modules], ["Recognize", "Shape", "Discern", "Cultivate"])
        self.assertEqual(modules[0].span, "1 week")
        self.assertEqual(float(modules[0].effort_hours), 2.0)
        self.assertTrue(modules[0].expectations[0].startswith("Likely able"))   # outcomes, in the model's old column

    def test_second_apply_is_refused_and_delete_then_reimport_works(self):
        self.assertEqual(self._post(_text(), apply=True).status_code, 201)
        again = self._post(_text(), apply=True)
        self.assertEqual(again.status_code, 409)
        self.assertEqual(Course.objects.count(), 1)
        slug = Course.objects.get().slug
        self.assertEqual(self.client.delete(f"{self.base}/{slug}").status_code, 204)
        self.assertEqual(self._post(_text(), apply=True).status_code, 201)
        self.assertEqual(Course.objects.filter(deleted_at__isnull=True).count(), 1)

    def test_a_scaffold_for_another_group_is_red_and_refused(self):
        from groups.models.dec_enums import GroupType
        from groups.services.groups import GroupService
        GroupService.create_group(title="Other", group_type=GroupType.COMMUNITY, created_by=self.user, slug="other-group")
        r = self._post(_text("other-group"), apply=True)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["state"], "red")
        self.assertEqual(Course.objects.count(), 0)

    def test_a_module_id_survives_a_reimport(self):
        wanted = "6f1d8c0e-3a52-4a8e-9f0b-0c4f5e6a7b81"
        text = _text().replace("## Module: Recognize — Dancing Backwards\n\n```yaml\n",
                               f"## Module: Recognize — Dancing Backwards\n\n```yaml\nid: {wanted}\n")
        self.assertEqual(self._post(text, apply=True).status_code, 201)
        self.assertEqual(str(Module.objects.get(title__startswith="Recognize").id), wanted)

    def test_export_of_the_imported_course_carries_the_same_values(self):
        self._post(_text(), apply=True)
        slug = Course.objects.get().slug
        md = self.client.get(f"{self.base}/{slug}/scaffold").json()["markdown"]
        back = parse_scaffold_text(md, Path("/nonexistent/x.md"))
        original = parse_scaffold_text(_text(), Path("/nonexistent/y.md"))
        for key in ("format", "summary", "learning_objectives", "estimated_total_course_hours"):
            self.assertEqual(back.header[key], original.header[key], key)
        for got, want in zip(back.modules, original.modules):
            for key in ("summary", "learning_objectives", "span", "effort_hours", "content"):
                self.assertEqual(got.fields[key], want.fields[key], f"{want.title}.{key}")

    def test_missing_markdown_is_a_400(self):
        self.assertEqual(self.client.post(self.url, {}, format="json").status_code, 400)
