from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from commons.models import Leaf
from writing.models import LeafPlacement


class LeafSchedulingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username='scheduled-maker')
        cls.leaf = Leaf.objects.create(author=cls.user, body_text='Scheduled post')
        cls.ct = ContentType.objects.get_for_model(cls.user)

    def placement(self, **kwargs):
        return LeafPlacement.objects.create(leaf=self.leaf, placed_by=self.user,
            target_content_type=self.ct, target_object_id=self.user.pk, **kwargs)

    def test_schedule_requires_time(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.placement(status='scheduled')

    def test_future_is_hidden_and_task_only_activates_due_once(self):
        from writing.tasks import publish_scheduled_leaf_placements
        now = timezone.now()
        due = self.placement(status='scheduled', scheduled_for=now - timedelta(seconds=1))
        future = self.placement(status='scheduled', scheduled_for=now + timedelta(days=1))
        with patch('writing.producers.on_leaf_appeared') as appeared:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(publish_scheduled_leaf_placements()['published'], 1)
                self.assertEqual(publish_scheduled_leaf_placements()['published'], 0)
            appeared.assert_called_once()
        due.refresh_from_db()
        future.refresh_from_db()
        self.assertEqual(due.status, 'active')
        self.assertGreaterEqual(due.appeared_at, now)
        self.assertIsNone(future.appeared_at)

    def test_scheduled_repost_is_a_new_row_and_does_not_notify(self):
        client = APIClient()
        client.force_authenticate(self.user)
        data = {'leaf_id': str(self.leaf.pk), 'targets': [{'type': 'user', 'id': str(self.user.pk)}],
                'scheduled_for': (timezone.now() + timedelta(days=1)).isoformat()}
        with patch('writing.producers.on_leaf_appeared') as appeared:
            with self.captureOnCommitCallbacks(execute=True):
                for _ in range(2):
                    response = client.post('/api/writing/placements/create', data, format='json')
                    self.assertEqual(response.status_code, 201, response.content)
            appeared.assert_not_called()
        self.assertEqual(LeafPlacement.objects.filter(status='scheduled').count(), 2)

    def test_immediate_placement_notifies_once_and_reuses_active_row(self):
        client = APIClient()
        client.force_authenticate(self.user)
        data = {'leaf_id': str(self.leaf.pk), 'targets': [{'type': 'user', 'id': str(self.user.pk)}]}
        with patch('writing.producers.on_leaf_appeared') as appeared:
            with self.captureOnCommitCallbacks(execute=True):
                for _ in range(2):
                    response = client.post('/api/writing/placements/create', data, format='json')
                    self.assertEqual(response.status_code, 201, response.content)
            appeared.assert_called_once()
        self.assertIsNotNone(LeafPlacement.objects.get().appeared_at)

    def test_real_follower_notice_uses_current_activity_schema(self):
        from fundamentals.models import Follow
        from activity.models import Action
        from writing.producers import on_leaf_appeared
        reader = get_user_model().objects.create_user(username='scheduled-reader')
        Follow.objects.create(follower=reader, following=self.user)
        placement = self.placement()
        on_leaf_appeared(placement)
        action = Action.objects.get(activity_code='storyline.leaf.published', object_id=str(self.leaf.pk))
        self.assertEqual(action.audience, {'type': 'users', 'ids': [str(reader.pk)]})
        self.assertEqual(action.channel, 'activity')
