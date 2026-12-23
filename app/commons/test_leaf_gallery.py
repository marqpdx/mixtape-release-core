from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from commons.models import Leaf, LeafEntry
from files.models import StoredFile
from groups.models import Group, GroupDecorator, GroupHasDecorator, GroupMembership


@override_settings(STORAGES={'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}}, MEDIA_URL='/media/')
class LeafGalleryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(username='gallery-owner')
        cls.admin = User.objects.create_user(username='gallery-admin')
        cls.other = User.objects.create_user(username='gallery-other')
        cls.group = Group.objects.create(sponsor=cls.owner, title='Gallery shop', slug='gallery-shop', group_type='community')
        for user, role in ((cls.owner, 'owner'), (cls.admin, 'admin')):
            GroupMembership.objects.create(group=cls.group, member_content_type=ContentType.objects.get_for_model(User),
                member_object_id=user.pk, roles=['member', role])

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.pairs = []
        for index in range(11):
            files = [StoredFile.objects.create(file_path=f'gallery_{index}_{size}.jpg',
                file_type='image/jpeg', uploaded_by=self.owner) for size in (2048, 400)]
            self.pairs.append({'image_file': str(files[0].pk), 'thumbnail_file': str(files[1].pk)})

    def create(self, pairs, **changes):
        data = {'sponsor_type': 'group', 'sponsor_id': str(self.group.pk), 'kind': 'image',
                'body_text': 'Gallery piece', 'publish': False, 'images': pairs}
        data.update(changes)
        return self.client.post('/api/writing/leaves', data, format='json')

    def test_create_one_and_three_images_with_cover_and_thumbnails(self):
        for count in (1, 3):
            response = self.create(self.pairs[:count])
            self.assertEqual(response.status_code, 201, response.content)
            self.assertEqual(len(response.data['images']), count)
            leaf = Leaf.objects.get(pk=response.data['id'])
            self.assertEqual(str(leaf.image_file_id), self.pairs[0]['image_file'])
            entries = list(leaf.entries.filter(kind='image', deleted_at__isnull=True).order_by('position'))
            self.assertEqual([str(entry.thumbnail_file_id) for entry in entries],
                             [pair['thumbnail_file'] for pair in self.pairs[:count]])

    def test_reorder_keeps_entries_and_moves_cover(self):
        response = self.create(self.pairs[:3])
        leaf = Leaf.objects.get(pk=response.data['id'])
        original = set(leaf.entries.values_list('pk', flat=True))
        order = [self.pairs[index] for index in (2, 0, 1)]
        moved = self.client.patch(f'/api/writing/leaves/{leaf.pk}', {'images': order}, format='json')
        self.assertEqual(moved.status_code, 200, moved.content)
        leaf.refresh_from_db()
        self.assertEqual(str(leaf.image_file_id), order[0]['image_file'])
        self.assertEqual(set(leaf.entries.filter(deleted_at__isnull=True).values_list('pk', flat=True)), original)
        self.assertEqual([image['image_file'] for image in moved.data['images']], [pair['image_file'] for pair in order])

    def test_remove_first_moves_cover_without_deleting_stored_files(self):
        response = self.create(self.pairs[:3])
        leaf = Leaf.objects.get(pk=response.data['id'])
        before = StoredFile.objects.count()
        moved = self.client.patch(f'/api/writing/leaves/{leaf.pk}', {'images': self.pairs[1:3]}, format='json')
        self.assertEqual(moved.status_code, 200, moved.content)
        leaf.refresh_from_db()
        self.assertEqual(str(leaf.image_file_id), self.pairs[1]['image_file'])
        self.assertEqual(leaf.entries.filter(deleted_at__isnull=True).count(), 2)
        self.assertEqual(StoredFile.objects.count(), before)

    def test_cap_refuses_before_creating_leaf_or_seed(self):
        from writing.models import Seed
        before = (Leaf.objects.count(), Seed.objects.count())
        self.assertEqual(self.create(self.pairs).status_code, 400)
        self.assertEqual((Leaf.objects.count(), Seed.objects.count()), before)
        with override_settings(COMMONS_MAX_LEAF_IMAGES=2):
            self.assertEqual(self.create(self.pairs[:3]).status_code, 400)

    def test_foreign_or_missing_thumbnail_files_are_refused(self):
        foreign = StoredFile.objects.create(file_path='private.jpg', file_type='image/jpeg', uploaded_by=self.other)
        self.assertEqual(self.create([{'image_file': str(foreign.pk), 'thumbnail_file': self.pairs[0]['thumbnail_file']}]).status_code, 400)
        self.assertEqual(self.create([{'image_file': self.pairs[0]['image_file']}]).status_code, 400)

    def test_group_admin_can_reuse_existing_gallery_files(self):
        response = self.create(self.pairs[:3])
        self.client.force_authenticate(self.admin)
        changed = self.client.patch(f"/api/writing/leaves/{response.data['id']}",
            {'images': list(reversed(self.pairs[:3]))}, format='json')
        self.assertEqual(changed.status_code, 200, changed.content)

    def test_unshared_first_photo_is_hidden_in_public_gallery_and_cover(self):
        from writing.api.serializers import LeafSerializer
        response = self.create([{**self.pairs[0], 'shared': False}, self.pairs[1]])
        leaf = Leaf.objects.get(pk=response.data['id'])
        private = LeafSerializer(leaf, context={'include_unshared_images': True}).data
        public = LeafSerializer(leaf).data
        self.assertEqual(len(private['images']), 2)
        self.assertEqual(len(public['images']), 1)
        self.assertEqual(public['image_file'], public['images'][0]['image_url'])
        self.assertNotEqual(public['image_file'], private['image_file'])

    def test_legacy_cover_is_readable_and_an_empty_gallery_clears_it(self):
        from writing.api.serializers import LeafSerializer
        leaf = Leaf.objects.create(author=self.owner, sponsor=self.group, image_file_id=self.pairs[0]['image_file'])
        images = LeafSerializer(leaf).data['images']
        self.assertEqual(len(images), 1)
        self.assertIsNone(images[0]['thumbnail_file'])
        changed = self.client.patch(f'/api/writing/leaves/{leaf.pk}', {'images': []}, format='json')
        self.assertEqual(changed.status_code, 200, changed.content)
        leaf.refresh_from_db()
        self.assertIsNone(leaf.image_file_id)
        self.assertEqual(changed.data['images'], [])

    def test_shopfront_and_follow_feed_keep_gallery_order(self):
        from fundamentals.services.follow_service import follow_target
        from writing.models import LeafPlacement
        response = self.create(self.pairs[:3], publish=True)
        leaf = Leaf.objects.get(pk=response.data['id'])
        GroupHasDecorator.objects.create(group=self.group, decorator=GroupDecorator.objects.get(code='can__Offer'))
        follow_target(follower=self.other, target=self.group)
        LeafPlacement.objects.create(leaf=leaf, placed_by=self.owner,
            target_content_type=ContentType.objects.get_for_model(Group), target_object_id=self.group.pk)
        self.client.force_authenticate(self.other)
        public = self.client.get('/api/commons/shopfronts/gallery-shop')
        self.assertEqual(public.status_code, 200)
        images = public.data['placements'][0]['leaf']['images']
        self.assertEqual([image['image_file'] for image in images], [pair['image_file'] for pair in self.pairs[:3]])
        feed = self.client.get('/api/writing/streams')
        self.assertEqual(feed.status_code, 200, feed.content)
        payload = feed.data.get('results', []) if isinstance(feed.data, dict) else feed.data
        self.assertEqual([image['image_file'] for image in payload[0]['images']], [pair['image_file'] for pair in self.pairs[:3]])
