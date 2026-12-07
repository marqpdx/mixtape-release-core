# Module.span_amount / span_unit: the structured duration, parsed from the author's span text (ADR §8, option 1).
from earthlab.models import Course, Module
from earthlab.tests.test_course_import import _text
from earthlab.tests.test_course_surface_api import _SurfaceBase


class ModuleSpanPartsTests(_SurfaceBase):
    def _module(self, span):
        m = Module(title="M", span=span)
        m.sync_span_parts()
        return m

    def test_parses_amount_and_unit(self):
        for text, amount, unit in [("1 week", 1, "week"), ("2 weeks", 2, "week"), ("1.5 days", 1.5, "day"),
                                   ("3 Hours", 3, "hour"), ("1 month", 1, "month")]:
            m = self._module(text)
            self.assertEqual((float(m.span_amount), m.span_unit), (amount, unit), text)

    def test_unparsed_or_empty_text_leaves_both_null(self):
        for text in ("soon", "", None, "a week or so"):
            m = self._module(text)
            self.assertIsNone(m.span_amount, text)
            self.assertIsNone(m.span_unit, text)

    def test_resync_clears_stale_parts(self):
        m = self._module("1 week")
        m.span = "soon"
        m.sync_span_parts()
        self.assertEqual((m.span_amount, m.span_unit), (None, None))

    def test_label_word_derives_from_the_parts(self):
        self.assertEqual(self._module("1 week").label_word, "Week")
        for text in ("2 weeks", "1 day", "soon", None):
            self.assertEqual(self._module(text).label_word, "Module", text)


class ModuleSpanSurfaceTests(_SurfaceBase):
    def test_import_fills_the_parts(self):
        r = self.client.post(f"{self.base}/import", {"markdown": _text(), "apply": True}, format="json")
        self.assertEqual(r.status_code, 201, r.json())
        first = Course.objects.get().modules.order_by("order_index").first()
        self.assertEqual(first.span, "1 week")
        self.assertEqual((float(first.span_amount), first.span_unit), (1.0, "week"))

    def test_steward_edit_keeps_the_parts_in_step(self):
        c = self._make("Knowledge Building")
        url = f"{self.base}/{c['slug']}/modules"
        mid = self.client.post(url, {"title": "Foundations"}, format="json").json()["id"]
        r = self.client.patch(f"{url}/{mid}", {"span": "2 weeks"}, format="json").json()
        self.assertEqual((r["span_amount"], r["span_unit"], r["label_word"]), (2.0, "week", "Module"))
        r = self.client.patch(f"{url}/{mid}", {"span": "1 week"}, format="json").json()
        self.assertEqual(r["label_word"], "Week")
        r = self.client.patch(f"{url}/{mid}", {"span": "soon"}, format="json").json()
        self.assertEqual((r["span_amount"], r["span_unit"], r["label_word"]), (None, None, "Module"))
