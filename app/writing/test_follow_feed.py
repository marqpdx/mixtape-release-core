from datetime import datetime, timedelta, timezone as dt_timezone

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from commons.models import Leaf
from fundamentals.models import Follow
from groups.models import Group
from writing.models import LeafPlacement


@override_settings(TIME_ZONE='UTC')
class FollowFeedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.writer = get_user_model().objects.create_user(username='feed-writer')
        cls.reader = get_user_model().objects.create_user(username='feed-reader')
        cls.group = Group.objects.create(title='Feed shop', group_type='community', sponsor=cls.writer)
        cls.day = datetime(2026, 12, 1, 12, tzinfo=dt_timezone.utc)

    def posts(self, target, count):
        ct = ContentType.objects.get_for_model(target)
        return [LeafPlacement.objects.create(
            leaf=Leaf.objects.create(author=self.writer), placed_by=self.writer,
            target_content_type=ct, target_object_id=target.pk,
            appeared_at=self.day + timedelta(seconds=i),
        ) for i in range(count)]

    def follow(self, target, **kwargs):
        from fundamentals.services.follow_service import follow_target
        follow, _ = follow_target(follower=self.reader, target=target, **kwargs)
        Follow.objects.filter(pk=follow.pk).update(created_at=self.day - timedelta(days=1))
        follow.refresh_from_db()
        return follow

    def test_five_today_then_next_five_tomorrow(self):
        from writing.follow_feed import appearances_for_follow
        follow = self.follow(self.group)
        self.posts(self.group, 10)
        today = appearances_for_follow(follow, now=self.day + timedelta(hours=1))
        tomorrow = appearances_for_follow(follow, now=self.day + timedelta(days=1))
        self.assertEqual(len(today), 5)
        self.assertEqual(len(tomorrow), 10)
        self.assertEqual([release.date() for _, release in tomorrow].count(self.day.date()), 5)

    def test_backlog_older_than_seven_days_drops(self):
        from writing.follow_feed import appearances_for_follow
        follow = self.follow(self.group, daily_cap=1)
        self.posts(self.group, 10)
        result = appearances_for_follow(follow, now=self.day + timedelta(days=8))
        self.assertEqual(len(result), 8)

    def test_member_follow_remains_uncapped_and_legacy_compatible(self):
        from fundamentals.services.follow_service import follow_user, get_following_ids
        from writing.follow_feed import appearances_for_follow
        follow, _ = follow_user(follower=self.reader, target=self.writer)
        Follow.objects.filter(pk=follow.pk).update(created_at=self.day - timedelta(days=1))
        follow.refresh_from_db()
        self.posts(self.writer, 10)
        self.assertIsNone(follow.daily_cap)
        self.assertEqual(follow.followed, self.writer)
        self.assertEqual(get_following_ids(self.reader), [self.writer.pk])
        self.assertEqual(len(appearances_for_follow(follow, now=self.day + timedelta(hours=1))), 10)

    def test_notifications_follow_the_same_cap_and_are_idempotent(self):
        from activity.models import Action
        from writing.follow_feed import notify_follow
        follow = self.follow(self.group)
        self.posts(self.group, 10)
        notify_follow(follow.pk, now=self.day + timedelta(hours=1))
        notify_follow(follow.pk, now=self.day + timedelta(hours=1))
        self.assertEqual(Action.objects.filter(activity_code='storyline.leaf.published').count(), 5)
        notify_follow(follow.pk, now=self.day + timedelta(days=1))
        self.assertEqual(Action.objects.filter(activity_code='storyline.leaf.published').count(), 10)

    def test_stream_endpoint_keeps_leaf_fields_and_adds_appearance_metadata(self):
        self.follow(self.group)
        placements = self.posts(self.group, 2)
        client = APIClient()
        client.force_authenticate(self.reader)
        response = client.get('/api/writing/streams')
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        items = data['results'] if isinstance(data, dict) else data
        self.assertEqual(len(items), 2)
        self.assertIn('body_text', items[0])
        self.assertIn('author', items[0])
        self.assertIsNotNone(items[0]['appeared_at'])
        self.assertEqual({row['appearance_id'] for row in items}, {str(p.pk) for p in placements})

    def test_group_follow_http_and_repeated_follow_remain_idempotent(self):
        client = APIClient()
        client.force_authenticate(self.reader)
        data = {'target_type': 'group', 'target_id': str(self.group.pk)}
        self.assertEqual(client.post('/api/workbench/follows', data).status_code, 201)
        self.assertEqual(client.post('/api/workbench/follows', data).status_code, 200)
        listing = client.get('/api/workbench/follows/list')
        self.assertEqual(listing.status_code, 200, listing.content)
        self.assertEqual(listing.json()[0]['target_type'], 'group')
        self.assertEqual(Follow.objects.get().daily_cap, 5)

    def test_self_follow_rejected_and_refollow_reactivates_existing_target(self):
        from fundamentals.services.follow_service import FollowError, follow_target, unfollow_user
        with self.assertRaises(FollowError):
            follow_target(follower=self.reader, target=self.reader)
        follow = self.follow(self.group)
        self.assertTrue(unfollow_user(follower=self.reader, target=self.group))
        same, _ = follow_target(follower=self.reader, target=self.group)
        self.assertEqual(same.pk, follow.pk)
        self.assertIsNone(same.deleted_at)

    @override_settings(COMMONS_DEFAULT_AREA='portland', COMMONS_AREAS={
        'portland': {'timezone': 'America/Los_Angeles'},
    })
    def test_cap_uses_the_local_day_across_utc_midnight(self):
        from writing.follow_feed import appearances_for_follow
        self.day = datetime(2026, 12, 1, 23, 55, tzinfo=dt_timezone.utc)
        follow = self.follow(self.group, daily_cap=1)
        placements = self.posts(self.group, 2)
        LeafPlacement.objects.filter(pk=placements[1].pk).update(
            appeared_at=self.day + timedelta(minutes=10),
        )
        # Both posts are on Dec 1 in Portland, though their UTC dates differ.
        self.assertEqual(len(appearances_for_follow(follow, now=self.day + timedelta(hours=1))), 1)
