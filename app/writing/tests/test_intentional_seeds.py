from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from rest_framework.test import APIClient

from commons.models import Leaf
from groups.models import Group, GroupMembership
from writing.models import Seed
from writing.services import promote_seed_to_leaf, quick_post_leaf


class IntentionalSeedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user(username='intentional-capture-owner')
        cls.group = Group.objects.create(sponsor=cls.owner, title='Shop', slug='intentional-shop', group_type='community')
        GroupMembership.objects.create(group=cls.group,
            member_content_type=ContentType.objects.get_for_model(get_user_model()),
            member_object_id=cls.owner.pk, roles=['member', 'owner'])

    def test_direct_group_post_and_member_composition_do_not_create_seeds(self):
        for sponsor in (self.group, self.owner):
            leaf = quick_post_leaf(author=self.owner, sponsor=sponsor, body_text='Direct composition', publish=False)
            self.assertEqual(leaf.sponsor, sponsor)
            self.assertIsNone(leaf.origin_seed_id)
            self.assertIsNone(leaf.published_at)
        self.assertEqual(Seed.objects.count(), 0)

    def test_intentional_capture_and_its_promotion_keep_seed_and_provenance(self):
        client = APIClient()
        client.force_authenticate(self.owner)
        response = client.post('/api/writing/seeds', {'body_text': 'My intentional raw note', 'kind': 'text'}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        seed = Seed.objects.get(pk=response.data['id'])
        leaf = promote_seed_to_leaf(seed=seed, author=self.owner)
        self.assertEqual(leaf.origin_seed_id, seed.pk)
        self.assertTrue(Seed.objects.filter(pk=seed.pk).exists())
        self.assertEqual(Seed.objects.count(), 1)

    def test_maker_api_creates_leaf_without_notebook_noise(self):
        client = APIClient()
        client.force_authenticate(self.owner)
        response = client.post('/api/writing/leaves', {'sponsor_type': 'group',
            'sponsor_id': str(self.group.pk), 'body_text': 'A piece for the shop', 'publish': False}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertIsNone(Leaf.objects.get(pk=response.data['id']).origin_seed_id)
        self.assertEqual(Seed.objects.count(), 0)
