from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from commons.models import Leaf
from groups.models import Group, GroupMembership
from writing.models import LeafPlacement


class PlacementReschedulingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(username='reschedule-owner')
        cls.admin = User.objects.create_user(username='reschedule-admin')
        cls.author = User.objects.create_user(username='reschedule-author')
        cls.group = Group.objects.create(sponsor=cls.owner, title='Reschedule shop', group_type='community')
        user_ct = ContentType.objects.get_for_model(User)
        for user, role in ((cls.owner, 'owner'), (cls.admin, 'admin')):
            GroupMembership.objects.create(group=cls.group, member_content_type=user_ct,
                member_object_id=user.pk, roles=['member', role])
        cls.leaf = Leaf.objects.create(author=cls.author, sponsor=cls.group)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.original = timezone.now() + timedelta(days=2)
        self.placement = LeafPlacement.objects.create(leaf=self.leaf, placed_by=self.author,
            target_content_type=ContentType.objects.get_for_model(Group), target_object_id=self.group.pk,
            status='scheduled', scheduled_for=self.original)

    def move(self, when):
        return self.client.patch(f'/api/writing/placements/{self.placement.pk}',
            {'scheduled_for': when.isoformat()}, format='json')

    def test_move_forward_and_back_uses_shared_sponsor_permission(self):
        for user, offset in ((self.owner, 1), (self.admin, -1)):
            self.client.force_authenticate(user)
            new_time = self.original + timedelta(days=offset)
            response = self.move(new_time)
            self.assertEqual(response.status_code, 200, response.content)
            self.placement.refresh_from_db()
            self.assertEqual(self.placement.scheduled_for, new_time)
            self.assertIsNone(self.placement.appeared_at)
        self.assertEqual(LeafPlacement.objects.count(), 1)

    def test_past_time_is_refused(self):
        response = self.move(timezone.now() - timedelta(seconds=1))
        self.assertEqual(response.status_code, 400)
        self.assertIn('future', str(response.data).lower())

    def test_appeared_placement_is_refused(self):
        self.placement.status = 'active'
        self.placement.appeared_at = timezone.now()
        self.placement.save()
        response = self.move(self.original)
        self.assertEqual(response.status_code, 400)
        self.assertIn('appeared', str(response.data).lower())

    def test_rescinded_placement_is_refused(self):
        self.placement.status = 'rescinded'
        self.placement.save()
        response = self.move(self.original)
        self.assertEqual(response.status_code, 400)
        self.assertIn('rescinded', str(response.data).lower())

    def test_authorship_without_sponsor_role_is_not_enough(self):
        self.client.force_authenticate(self.author)
        self.assertEqual(self.move(self.original).status_code, 403)

    def test_beat_uses_new_time_and_notifies_once(self):
        from writing.tasks import publish_scheduled_leaf_placements
        moved = self.original + timedelta(days=1)
        self.assertEqual(self.move(moved).status_code, 200)
        with patch('writing.producers.on_leaf_appeared') as appeared:
            with self.captureOnCommitCallbacks(execute=True):
                with patch('writing.tasks.timezone.now', return_value=self.original + timedelta(seconds=1)):
                    self.assertEqual(publish_scheduled_leaf_placements()['published'], 0)
                with patch('writing.tasks.timezone.now', return_value=moved + timedelta(seconds=1)):
                    self.assertEqual(publish_scheduled_leaf_placements()['published'], 1)
                    self.assertEqual(publish_scheduled_leaf_placements()['published'], 0)
            appeared.assert_called_once()
