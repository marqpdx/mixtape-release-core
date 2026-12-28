from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from dispatch.access import accessible_dispatch_content
from writing.models import WorkingDocument, WritingPiece


BODY = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Words."}]}]}


class DraftArchiveTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="archiver", email="a@example.com", password="pass")
        self.other = User.objects.create_user(username="stranger", email="s@example.com", password="pass")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.piece = WritingPiece(author=self.user, title="Old notes", status="draft", body_json=BODY)
        self.piece.set_sponsor(self.user)
        self.piece.set_submitted_by(self.user)
        self.piece.save()
        WorkingDocument.objects.create(piece=self.piece, user=self.user, body_json=BODY, auto_save_count=1)
        self.url = f"/api/writing/pieces/{self.piece.pk}"

    def listed(self, **params):
        response = self.client.get("/api/writing/drafts", {
            "sponsor_type": "member", "sponsor_slug": self.user.username, "filter": "all", **params,
        })
        self.assertEqual(response.status_code, 200)
        return [str(row["piece"]["id"]) for row in response.data]

    def test_archive_and_restore_move_between_lists(self):
        self.assertEqual(self.client.post(f"{self.url}/archive").status_code, 200)
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.listed(status="archived"), [str(self.piece.pk)])
        self.assertEqual(self.client.post(f"{self.url}/restore").status_code, 200)
        self.assertEqual(self.listed(), [str(self.piece.pk)])
        self.assertEqual(self.listed(status="archived"), [])

    def test_only_drafts_archive_and_only_archived_restore(self):
        self.assertEqual(self.client.post(f"{self.url}/restore").status_code, 409)
        self.piece.publish()
        self.assertEqual(self.client.post(f"{self.url}/archive").status_code, 409)

    def test_stranger_cannot_archive(self):
        self.client.force_authenticate(user=self.other)
        self.assertEqual(self.client.post(f"{self.url}/archive").status_code, 403)

    def test_archived_draft_is_closed_to_editing_and_publishing(self):
        self.piece.archive()
        self.assertEqual(self.client.get(f"{self.url}/working-copy").status_code, 409)
        self.assertEqual(
            self.client.put(f"{self.url}/working-copy", {"title": "New"}, format="json").status_code, 409
        )
        self.assertEqual(self.client.patch(self.url, {"title": "New"}, format="json").status_code, 409)
        self.assertEqual(self.client.post(f"{self.url}/publish", {}, format="json").status_code, 409)
        self.piece.refresh_from_db()
        self.assertEqual((self.piece.status, self.piece.title), ("archived", "Old notes"))
        self.assertFalse(accessible_dispatch_content(self.user, write=True).exists())
