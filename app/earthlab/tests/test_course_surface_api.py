# Slice 1 (blank-page course surface) endpoint tests. Synthetic data only.
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from earthlab.models import Course
from groups.models.dec_enums import GroupType
from groups.services.groups import GroupService


class _SurfaceBase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="surf-steward", password="x")
        self.group = GroupService.create_group(
            title="Surface Group", group_type=GroupType.COMMUNITY,
            created_by=self.user, slug="surface-group")
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.base = "/api/earthlab/surface-group/courses"

    def _make(self, title, **kw):
        r = self.client.post(self.base, {"title": title, **kw}, format="json")
        self.assertEqual(r.status_code, 201)
        return r.json()


class CourseSurfaceApiTests(_SurfaceBase):
    def test_list_filters_by_q_on_title_and_description(self):
        self._make("Knowledge Building")
        self._make("Gardening", summary="soil and knowledge")
        self._make("Pottery")
        titles = lambda q: sorted(c["title"] for c in self.client.get(self.base, {"q": q}).json())
        self.assertEqual(titles("knowledge"), ["Gardening", "Knowledge Building"])
        self.assertEqual(titles("pott"), ["Pottery"])
        self.assertEqual(len(self.client.get(self.base).json()), 3)

    def test_scaffold_export_and_preview_write_nothing(self):
        c = self._make("Knowledge Building", body="About knowing.")
        before = Course.objects.count()
        md = self.client.get(f"{self.base}/{c['slug']}/scaffold").json()["markdown"]
        self.assertIn("title: Knowledge Building", md)
        self.assertIn("## Description", md)
        r = self.client.post(f"{self.base}/{c['slug']}/preview", {}, format="json").json()
        self.assertEqual(Course.objects.count(), before)
        self.assertIn(r["state"], ("yellow", "red"))
        self.assertFalse(any(f["level"] == "red" for f in r["findings"]),
                         r["findings"])  # a fresh draft is yellow, never red
        self.assertFalse(any("already exists" in f["message"] for f in r["findings"]))

    def test_preview_ignored_clears_the_yellow(self):
        c = self._make("Knowledge Building", body="x")
        url = f"{self.base}/{c['slug']}/preview"
        has = lambda r, k: any(f"'{k}'" in f["message"] for f in r["findings"])
        self.assertTrue(has(self.client.post(url, {}, format="json").json(), "cohort"))
        r = self.client.post(url, {"ignored": ["cohort"]}, format="json").json()
        self.assertFalse(has(r, "cohort"))

    def test_description_filled_clears_its_yellow_and_ignore_works(self):
        c = self._make("Plain")
        url = f"{self.base}/{c['slug']}/preview"
        has = lambda r: any("'description'" in f["message"] for f in r["findings"])
        self.assertTrue(has(self.client.post(url, {}, format="json").json()))
        self.assertFalse(has(self.client.post(url, {"ignored": ["description"]}, format="json").json()))
        self.client.patch(f"{self.base}/{c['slug']}", {"body": "Words."}, format="json")
        self.assertFalse(has(self.client.post(url, {}, format="json").json()))


class ModuleSurfaceApiTests(_SurfaceBase):
    """Slice 2: modules in the record, persisted ignores, modules in the scaffold."""

    def _course(self):
        return self._make("Knowledge Building", body="About knowing.")

    def test_create_list_edit_delete_module(self):
        c = self._course()
        url = f"{self.base}/{c['slug']}/modules"
        m = self.client.post(url, {"title": "Foundations"}, format="json")
        self.assertEqual(m.status_code, 201)
        mid = m.json()["id"]
        self.assertEqual(self.client.post(url, {"title": "foundations"}, format="json").status_code, 400)
        self.assertEqual(self.client.post(url, {"title": " "}, format="json").status_code, 400)
        self.client.post(url, {"title": "Shape"}, format="json")
        self.assertEqual([x["title"] for x in self.client.get(url).json()], ["Foundations", "Shape"])
        r = self.client.patch(f"{url}/{mid}", {
            "summary": "What repeats.", "span": "1 week", "effort_hours": 2.5,
            "expectations": ["Likely able to tell a pattern from an instance."]}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["effort_hours"], 2.5)
        self.assertEqual(self.client.patch(f"{url}/{mid}", {"effort_hours": "lots"}, format="json").status_code, 400)
        self.assertEqual(self.client.delete(f"{url}/{mid}").status_code, 204)
        self.assertEqual([x["title"] for x in self.client.get(url).json()], ["Shape"])

    def test_modules_appear_in_scaffold_and_readiness(self):
        c = self._course()
        url = f"{self.base}/{c['slug']}/modules"
        self.client.post(url, {"title": "Foundations"}, format="json")
        md = self.client.get(f"{self.base}/{c['slug']}/scaffold").json()["markdown"]
        self.assertIn("## Module: Foundations", md)
        r = self.client.post(f"{self.base}/{c['slug']}/preview", {}, format="json").json()
        self.assertTrue(any("Module: Foundations" in f["where"] and "'summary'" in f["message"]
                            for f in r["findings"]), r["findings"])
        self.assertFalse(any("no home" in f["message"] for f in r["findings"]))

    def test_ignored_persists_on_the_course_and_drives_preview(self):
        c = self._course()
        slug = c["slug"]
        self.assertEqual(c["ignored"], [])
        r = self.client.patch(f"{self.base}/{slug}", {"ignored": ["cohort"]}, format="json")
        self.assertEqual(r.json()["ignored"], ["cohort"])
        pre = self.client.post(f"{self.base}/{slug}/preview", {}, format="json").json()
        self.assertFalse(any("'cohort'" in f["message"] for f in pre["findings"]))
        pre = self.client.post(f"{self.base}/{slug}/preview", {"ignored": []}, format="json").json()
        self.assertTrue(any("'cohort'" in f["message"] for f in pre["findings"]))
