# The Course Packet: a course-scope Collection linked to the Course by a course_packet Relationship.
# Synthetic data only. puddlejump zz/design-course-packet-2026-12-06.md.
import uuid
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from rest_framework.test import APIClient

from curation.models import Collection, CollectionItem
from earthlab import packet_service
from earthlab.choices import CourseStatus
from earthlab.models import Cohort, Course, Enrollment
from groups.models import Group
from groups.models.dec_enums import GroupType
from groups.services.groups import GroupService
from relations.models import Relationship
from writing.models import WritingPiece


class PacketTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.steward = User.objects.create_user(username="pk-steward", password="x")
        self.learner = User.objects.create_user(username="pk-learner", password="x")
        self.outsider = User.objects.create_user(username="pk-outsider", password="x")
        self.group = GroupService.create_group(
            title="Packet Group", group_type=GroupType.COMMUNITY, created_by=self.steward, slug="packet-group")
        gct = ContentType.objects.get_for_model(Group)
        self.course = Course.objects.create(
            title="Craft", slug="craft", status=CourseStatus.PUBLISHED,
            sponsor_content_type=gct, sponsor_object_id=self.group.id)
        self.other_course = Course.objects.create(
            title="Other", slug="other", status=CourseStatus.PUBLISHED,
            sponsor_content_type=gct, sponsor_object_id=self.group.id)
        self.cohort = Cohort.objects.create(course=self.course, title="Cohort One")
        Enrollment.objects.create(cohort=self.cohort, user=self.learner)
        self.api = APIClient()
        self.steward_url = "/api/earthlab/packet-group/courses/craft/packet"
        self.base = f"/api/earthlab/packet-group/courses/craft/cohorts/{self.cohort.id}/packet"

    def _item(self, packet, **kw):
        return CollectionItem.objects.create(collection=packet, **kw)

    def _piece(self, title="Syllabus"):
        gct = ContentType.objects.get_for_model(Group)
        return WritingPiece.objects.create(
            title=title, sponsor_content_type=gct, sponsor_object_id=self.group.id,
            body_json={"type": "doc", "content": []})

    # --- the service ---
    def test_ensure_packet_creates_once_and_links_by_relationship(self):
        self.assertIsNone(packet_service.get_packet(self.course))
        a = packet_service.ensure_packet(self.course, self.steward)
        b = packet_service.ensure_packet(self.course, self.steward)
        self.assertEqual(a.id, b.id)
        self.assertEqual((a.scope, a.visibility), ("course", "private"))
        self.assertEqual(Relationship.objects.filter(relationship_type__slug="course_packet").count(), 1)
        self.assertEqual(Collection.objects.filter(scope="course").count(), 1)
        self.assertIsNone(packet_service.get_packet(self.other_course))

    # --- the steward endpoint ---
    def test_steward_peeks_then_opens_the_packet(self):
        self.api.force_authenticate(self.steward)
        self.assertIsNone(self.api.get(self.steward_url).json()["collection_id"])
        opened = self.api.post(self.steward_url).json()
        self.assertTrue(opened["collection_id"])
        self.assertEqual(self.api.get(self.steward_url).json()["collection_id"], opened["collection_id"])
        self.assertEqual(self.api.post(self.steward_url).json()["collection_id"], opened["collection_id"])

    def test_a_plain_member_and_anonymous_cannot_open_the_packet(self):
        self.api.force_authenticate(self.learner)
        self.assertEqual(self.api.post(self.steward_url).status_code, 404)
        self.api.force_authenticate(None)
        self.assertIn(self.api.post(self.steward_url).status_code, (401, 403))

    # --- the learner endpoints ---
    def test_learner_sees_visible_items_in_order_and_not_hidden_or_unsupported_ones(self):
        packet = packet_service.ensure_packet(self.course, self.steward)
        piece = self._piece()
        wp_ct = ContentType.objects.get_for_model(WritingPiece)
        fid = uuid.uuid4()
        self._item(packet, content_type=wp_ct, content_object_id=piece.id, title="Syllabus", order_index=0)
        self._item(packet, content_object_id=fid, title="Week 1 handout.pdf", order_index=1)
        self._item(packet, is_folder=True, title="Readings", order_index=2)
        self._item(packet, content_object_id=uuid.uuid4(), title="Hidden", order_index=3, is_hidden=True)
        self._item(packet, content_type=ContentType.objects.get_for_model(Collection),
                   content_object_id=packet.id, title="A collection", order_index=4)
        self.api.force_authenticate(self.learner)
        data = self.api.get(self.base).json()
        self.assertEqual([(i["kind"], i["title"]) for i in data["items"]],
                         [("document", "Syllabus"), ("file", "Week 1 handout.pdf"), ("folder", "Readings")])
        self.assertEqual(data["items"][0]["document_id"], str(piece.id))
        self.assertEqual(data["items"][1]["file_id"], str(fid))

    def test_no_packet_yet_is_an_empty_list_for_a_learner(self):
        self.api.force_authenticate(self.learner)
        self.assertEqual(self.api.get(self.base).json()["items"], [])

    def test_a_non_enrolled_member_gets_a_404(self):
        packet_service.ensure_packet(self.course, self.steward)
        self.api.force_authenticate(self.outsider)
        self.assertEqual(self.api.get(self.base).status_code, 404)

    def test_document_is_served_only_if_it_is_a_visible_packet_item(self):
        packet = packet_service.ensure_packet(self.course, self.steward)
        piece, stray = self._piece("In packet"), self._piece("Not in packet")
        wp_ct = ContentType.objects.get_for_model(WritingPiece)
        self._item(packet, content_type=wp_ct, content_object_id=piece.id, order_index=0)
        self.api.force_authenticate(self.learner)
        ok = self.api.get(f"{self.base}/documents/{piece.id}")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["title"], "In packet")
        self.assertEqual(self.api.get(f"{self.base}/documents/{stray.id}").status_code, 404)

    def test_file_downloads_only_if_it_is_a_visible_packet_item_and_never_for_the_collection_proxys_reasons(self):
        packet = packet_service.ensure_packet(self.course, self.steward)
        fid, hidden, stray = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        self._item(packet, content_object_id=fid, order_index=0)
        self._item(packet, content_object_id=hidden, order_index=1, is_hidden=True)
        self.api.force_authenticate(self.learner)   # a Cohort learner who is not a Group member
        with mock.patch("earthlab.api.packet_views.download_source_file",
                        return_value=(b"%PDF-1", {"content-type": "application/pdf",
                                                  "content-disposition": 'attachment; filename="w1.pdf"'})) as dl:
            ok = self.api.get(f"{self.base}/files/{fid}/download")
            self.assertEqual((ok.status_code, ok.content, ok["Content-Type"]), (200, b"%PDF-1", "application/pdf"))
            self.assertEqual(self.api.get(f"{self.base}/files/{hidden}/download").status_code, 404)
            self.assertEqual(self.api.get(f"{self.base}/files/{stray}/download").status_code, 404)
            self.assertEqual(dl.call_count, 1)
        self.api.force_authenticate(self.outsider)
        with mock.patch("earthlab.api.packet_views.download_source_file") as dl:
            self.assertEqual(self.api.get(f"{self.base}/files/{fid}/download").status_code, 404)
            dl.assert_not_called()

    def test_the_packet_of_one_course_is_not_readable_through_another_courses_cohort(self):
        packet = packet_service.ensure_packet(self.other_course, self.steward)
        fid = uuid.uuid4()
        self._item(packet, content_object_id=fid, order_index=0)
        self.api.force_authenticate(self.learner)
        with mock.patch("earthlab.api.packet_views.download_source_file", return_value=(b"x", {})):
            self.assertEqual(self.api.get(f"{self.base}/files/{fid}/download").status_code, 404)

    def test_the_learner_page_and_the_steward_preview_both_carry_the_packet_list(self):
        packet = packet_service.ensure_packet(self.course, self.steward)
        self._item(packet, content_object_id=uuid.uuid4(), title="Week 1 handout.pdf", order_index=0)
        self.api.force_authenticate(self.learner)
        learn = self.api.get(f"/api/earthlab/packet-group/courses/craft/cohorts/{self.cohort.id}/learn").json()
        self.assertEqual([i["title"] for i in learn["packet"]], ["Week 1 handout.pdf"])
        self.api.force_authenticate(self.steward)
        preview = self.api.get("/api/earthlab/packet-group/courses/craft/preview/learn").json()
        self.assertEqual([i["title"] for i in preview["packet"]], ["Week 1 handout.pdf"])
