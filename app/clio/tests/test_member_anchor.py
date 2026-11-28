"""A member anchors as `User` (CustomUser), not `UserProfile` (CTO, 2026-11-27)."""
import importlib

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase

from clio import services as clio_services
from clio.models import KeeperFinding
from profiles.models import UserProfile
from profiles.services.profiles import ensure_user_profile

User = get_user_model()
migration = importlib.import_module("clio.migrations.0007_keeperfinding_sponsor_user_anchor")


def _finding(sponsor_ct, sponsor_id, signal="nag"):
    return KeeperFinding.objects.create(
        keeper_id="test.keeper",
        finding_type="t",
        suggested_clio_signal=signal,
        sponsor_content_type=sponsor_ct,
        sponsor_object_id=sponsor_id,
    )


class KeeperSignalReaderTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="anchor_a", password="testpass123")
        self.other = User.objects.create_user(username="anchor_b", password="testpass123")
        self.profile = ensure_user_profile(self.user)
        self.user_ct = ContentType.objects.get_for_model(User)
        self.profile_ct = ContentType.objects.get_for_model(UserProfile)

    def test_finds_a_user_sponsored_finding(self):
        f = _finding(self.user_ct, self.user.pk)
        got = clio_services.get_keeper_signal_for_profile(self.profile, signals=["nag"])
        self.assertEqual(got, f)

    def test_still_finds_a_legacy_profile_sponsored_finding(self):
        f = _finding(self.profile_ct, self.profile.pk)
        got = clio_services.get_keeper_signal_for_profile(self.profile, signals=["nag"])
        self.assertEqual(got, f)

    def test_does_not_find_another_members_finding(self):
        _finding(self.user_ct, self.other.pk)
        self.assertIsNone(clio_services.get_keeper_signal_for_profile(self.profile, signals=["nag"]))


class SponsorMigrationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="anchor_m", password="testpass123")
        self.profile = ensure_user_profile(self.user)
        self.user_ct = ContentType.objects.get_for_model(User)
        self.profile_ct = ContentType.objects.get_for_model(UserProfile)

    def test_moves_a_profile_sponsor_to_the_user_and_back(self):
        f = _finding(self.profile_ct, self.profile.pk)
        migration.to_user_anchor(apps, None)
        f.refresh_from_db()
        self.assertEqual((f.sponsor_content_type_id, f.sponsor_object_id), (self.user_ct.id, self.user.pk))
        migration.to_profile_anchor(apps, None)
        f.refresh_from_db()
        self.assertEqual((f.sponsor_content_type_id, f.sponsor_object_id), (self.profile_ct.id, self.profile.pk))

    def test_leaves_an_unresolvable_profile_sponsor_unchanged(self):
        import uuid
        missing = uuid.uuid4()
        f = _finding(self.profile_ct, missing)
        migration.to_user_anchor(apps, None)
        f.refresh_from_db()
        self.assertEqual((f.sponsor_content_type_id, f.sponsor_object_id), (self.profile_ct.id, missing))
