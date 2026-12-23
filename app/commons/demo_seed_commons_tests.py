from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
from django.db import connection
from django.test import TestCase, override_settings

from commons.models import CommonsItem, Leaf, LeafEntry
from files.models import StoredFile
from fundamentals.models import Follow
from groups.models import Group
from groups.services.groups import GroupService
from tapestry.models import Location, Place
from writing.models import LeafPlacement


class DemoSeedCommonsTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix='demo_seed_commons_')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        settings = override_settings(DEBUG=True, COMMONS_DEMO_LOCAL=True, MEDIA_ROOT=self.root,
            MEDIA_URL='/demo_seed_media/', EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend',
            CELERY_BROKER_URL='memory://', STORAGES={
                'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
                'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
        settings.enable()
        self.addCleanup(settings.disable)
        self.real_owner = get_user_model().objects.create_user(username='non-demo-owner')
        self.real_group = GroupService.create_group(title='Non-demo shop', group_type='community', created_by=self.real_owner)
        self.real_leaf = Leaf.objects.create(author=self.real_owner, sponsor=self.real_group, body_text='Keep this')

    def seed(self, **kwargs):
        output = StringIO()
        call_command('demo_seed_commons', stdout=output, **kwargs)
        return output.getvalue()

    def counts(self):
        return [model.objects.count() for model in (
            get_user_model(), Group, CommonsItem, Leaf, LeafEntry, StoredFile, Place, Location, Follow, LeafPlacement)]

    def test_seed_is_idempotent_and_has_photos_schedules_drafts_and_offers(self):
        from PIL import Image
        from bazaar.models import BazaarOffering, VendorPaymentProfile
        with patch('bazaar.payments.stripe_service.StripeService._get_stripe') as stripe:
            with patch('writing.producers.on_leaf_appeared') as appeared:
                self.seed()
                before = self.counts()
                media = sorted(str(path) for path in self.root.rglob('*.jpg'))
                self.seed()
                self.assertEqual(self.counts(), before)
                self.assertEqual(sorted(str(path) for path in self.root.rglob('*.jpg')), media)
                stripe.assert_not_called()
                appeared.assert_not_called()
        self.assertEqual(Group.objects.filter(slug__startswith='demo-seed-commons-').count(), 2)
        leaves = Leaf.objects.filter(author__username__startswith='demo_seed_commons_')
        self.assertEqual(leaves.count(), 30)
        self.assertTrue(leaves.filter(state='open').exists())
        self.assertTrue(LeafPlacement.objects.filter(leaf__in=leaves, status='scheduled').exists())
        self.assertEqual(LeafEntry.objects.filter(leaf__in=leaves, kind='image', deleted_at__isnull=True).count(), 90)
        self.assertEqual(len(media), 180)
        sizes = set()
        for path in media:
            with Image.open(path) as photo:
                sizes.add(photo.size)
        self.assertEqual(sizes, {(2048, 2048), (400, 400)})
        self.assertTrue(BazaarOffering.objects.filter(asset_object_id__in=leaves.values('pk')).exists())
        self.assertFalse(VendorPaymentProfile.objects.exists())
        self.assertEqual(Follow.objects.filter(follower__username__startswith='demo_seed_commons_').count(), 8)
        image = StoredFile.objects.filter(source='demo_seed_commons').first()
        with override_settings(ROOT_URLCONF='commons.demo_seed_commons_urls'):
            response = self.client.get(image.url)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(b''.join(response.streaming_content))

    def test_purge_removes_only_seed_rows_and_media(self):
        before = self.counts()
        sentinel = self.root / 'non-demo.txt'
        sentinel.write_text('Keep this')
        self.seed()
        self.seed(purge=True)
        self.assertEqual(self.counts(), before)
        self.assertTrue(Leaf.objects.filter(pk=self.real_leaf.pk).exists())
        self.assertEqual(sentinel.read_text(), 'Keep this')
        self.assertFalse(list(self.root.rglob('*.jpg')))
        self.seed(purge=True)
        self.assertEqual(self.counts(), before)

    def test_purge_refuses_to_cascade_into_non_seed_content(self):
        self.seed()
        owner = get_user_model().objects.get(username='demo_seed_commons_vintage_owner')
        other = Leaf.objects.create(author=owner, body_text='New content outside the seed')
        before = self.counts()
        with self.assertRaises(CommandError):
            self.seed(purge=True)
        self.assertEqual(self.counts(), before)
        self.assertTrue(Leaf.objects.filter(pk=other.pk).exists())
        (self.root / 'demo_seed_commons_manifest.json').unlink()
        with self.assertRaises(CommandError):
            self.seed(purge=True)
        self.assertEqual(self.counts(), before)

    def test_local_guard_has_no_force_option(self):
        for setting in ({'DEBUG': False}, {'COMMONS_DEMO_LOCAL': False},
                        {'EMAIL_BACKEND': 'django.core.mail.backends.smtp.EmailBackend'}):
            with self.subTest(setting=setting), override_settings(**setting):
                with self.assertRaises(CommandError):
                    self.seed()
        with self.assertRaises(TypeError):
            self.seed(force=True)
        for database in ({'NAME': 'crossroads_production'}, {'HOST': 'remote.example.test'}):
            with self.subTest(database=database), patch.dict(connection.settings_dict, database):
                with self.assertRaises(CommandError):
                    self.seed()

    def test_reset_replaces_the_demo_and_preserves_real_rows(self):
        self.seed()
        before = self.counts()
        self.seed(reset=True)
        self.assertEqual(self.counts(), before)
        self.assertTrue(Leaf.objects.filter(pk=self.real_leaf.pk).exists())

    def test_demo_bounds_make_closed_leaves_visible_in_the_local_lens(self):
        from commons.demo_seed_commons_config import DEMO_AREAS
        from commons.lenses import area_leaves
        self.seed()
        with override_settings(COMMONS_DEFAULT_AREA='portland', COMMONS_AREAS=DEMO_AREAS):
            leaves = area_leaves()
            self.assertEqual(leaves.count(), 24)
            self.assertEqual(leaves.values('place_id').distinct().count(), 2)

    def test_purge_refuses_shared_media_instead_of_breaking_another_record(self):
        self.seed()
        image = StoredFile.objects.filter(source='demo_seed_commons').first()
        StoredFile.objects.create(file_path=image.file_path, uploaded_by=self.real_owner)
        before = self.counts()
        with self.assertRaises(CommandError):
            self.seed(purge=True)
        self.assertEqual(self.counts(), before)
