# Slice 1 (blank-page course surface) endpoint tests. Synthetic data only.
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from earthlab.models import Course
from groups.models.dec_enums import GroupType
from groups.services.groups import GroupService


class CourseSurfaceApiTests(TestCase):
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
