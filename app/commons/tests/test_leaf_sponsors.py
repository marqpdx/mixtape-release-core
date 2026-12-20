from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from rest_framework.test import APIClient

from commons.models import Leaf
from groups.models import Group, GroupMembership


class LeafSponsorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.author = User.objects.create_user(username='leaf-writer')
        cls.admin = User.objects.create_user(username='leaf-shop-admin')
        cls.member = User.objects.create_user(username='leaf-shop-member')
        cls.group = Group.objects.create(title='Leaf shop', group_type='community', sponsor=cls.author)
        ct = ContentType.objects.get_for_model(User)
        for user, roles in ((cls.admin, ['admin']), (cls.member, ['member'])):
            GroupMembership.objects.create(group=cls.group, member_content_type=ct,
                                            member_object_id=user.pk, roles=roles)

    def setUp(self):
        self.client = APIClient()

    def test_legacy_creation_defaults_sponsor_to_author(self):
        from commons.access import can_act_for_leaf
        leaf = Leaf.objects.create(author=self.author)
        self.assertEqual(leaf.sponsor, self.author)
        self.assertTrue(can_act_for_leaf(self.author, leaf))
        self.assertFalse(can_act_for_leaf(self.admin, leaf))

    def test_group_admin_not_original_writer_controls_shop_leaf(self):
        from commons.access import can_act_for_leaf
        leaf = Leaf.objects.create(author=self.author, sponsor=self.group)
        self.assertTrue(can_act_for_leaf(self.admin, leaf))
        self.assertFalse(can_act_for_leaf(self.member, leaf))
        self.assertFalse(can_act_for_leaf(self.author, leaf))

    def test_edit_keeps_authorship_and_sponsor(self):
        leaf = Leaf.objects.create(author=self.author, sponsor=self.group)
        self.client.force_authenticate(self.admin)
        response = self.client.patch(f'/api/writing/leaves/{leaf.pk}', {'caption': 'Shop edit'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        leaf.refresh_from_db()
        self.assertEqual(leaf.author, self.author)
        self.assertEqual(leaf.sponsor, self.group)
        self.client.force_authenticate(self.member)
        self.assertEqual(self.client.patch(f'/api/writing/leaves/{leaf.pk}', {'caption': 'No'}).status_code, 403)

    def test_admin_creates_for_group_member_cannot(self):
        for user, expected in ((self.admin, 201), (self.member, 403)):
            self.client.force_authenticate(user)
            response = self.client.post('/api/writing/leaves', {
                'body_text': 'Shop post', 'sponsor_type': 'group', 'sponsor_id': str(self.group.pk),
            }, format='json')
            self.assertEqual(response.status_code, expected, response.content)
        leaf = Leaf.objects.get()
        self.assertEqual(leaf.sponsor, self.group)
        self.assertEqual(leaf.author, self.admin)

    def test_group_leaf_is_listed_for_admin_not_member(self):
        leaf = Leaf.objects.create(author=self.author, sponsor=self.group)
        for user, expected in ((self.admin, 1), (self.member, 0)):
            self.client.force_authenticate(user)
            response = self.client.get('/api/writing/leaves?drafts=true')
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertEqual(len(data.get('results', [])) if isinstance(data, dict) else len(data), expected)

    def test_publish_and_placement_use_sponsor_access(self):
        leaf = Leaf.objects.create(author=self.author, sponsor=self.group)
        self.client.force_authenticate(self.admin)
        response = self.client.post(f'/api/writing/leaves/{leaf.pk}/publish')
        self.assertEqual(response.status_code, 200, response.content)
        response = self.client.post('/api/writing/placements/create', {
            'leaf_id': str(leaf.pk), 'targets': [{'type': 'group', 'id': str(self.group.pk)}],
        }, format='json')
        self.assertEqual(response.status_code, 201, response.content)

    def test_promote_service_and_endpoint_use_sponsor_access(self):
        from writing.services import PromotionError, promote_leaf_to_working_copy
        leaf = Leaf.objects.create(author=self.author, sponsor=self.group, body_text='Shop story')
        with self.assertRaises(PromotionError):
            promote_leaf_to_working_copy(leaf=leaf, author=self.member)
        self.client.force_authenticate(self.admin)
        response = self.client.post(f'/api/writing/leaves/{leaf.pk}/promote')
        self.assertEqual(response.status_code, 201, response.content)
        leaf.refresh_from_db()
        self.assertIsNotNone(leaf.promoted_to_id)

    def test_reference_creation_keeps_source_and_group_sponsor(self):
        from writing.services import create_reference_leaf
        source = Leaf.objects.create(author=self.author, body_text='Source')
        leaf = create_reference_leaf(author=self.admin, source_object=source, sponsor=self.group)
        self.assertEqual(leaf.sponsor, self.group)
        self.assertEqual(leaf.author, self.admin)
        self.assertEqual(leaf.source, source)

    def test_member_can_still_edit_own_personal_leaf(self):
        leaf = Leaf.objects.create(author=self.author)
        self.client.force_authenticate(self.author)
        response = self.client.patch(f'/api/writing/leaves/{leaf.pk}', {'caption': 'Personal'})
        self.assertEqual(response.status_code, 200, response.content)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get(f'/api/writing/leaves/{leaf.pk}').status_code, 403)
