"""Commons pilot capabilities are independent of a Group's identity."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from groups.models import Group, GroupDecorator, GroupHasDecorator


class GroupCapabilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        owner = get_user_model().objects.create_user(username='capability-owner')
        cls.group = Group.objects.create(title='Capability shop', group_type='community', sponsor=owner)

    def assign(self, code, **kwargs):
        return GroupHasDecorator.objects.create(
            group=self.group, decorator=GroupDecorator.objects.get(code=code), **kwargs,
        )

    def test_business_implies_offer_but_not_public_location(self):
        from groups.capabilities import group_has_capability
        self.assign('isA__Business')
        self.assertTrue(group_has_capability(self.group, 'can__Offer'))
        self.assertFalse(group_has_capability(self.group, 'has__Location'))

    def test_offer_can_be_assigned_without_business_identity(self):
        from groups.capabilities import group_has_capability
        self.assign('can__Offer')
        self.assertTrue(group_has_capability(self.group, 'can__Offer'))
        self.assertFalse(self.group.decorator_links.filter(decorator__code='isA__Business').exists())

    def test_disabled_identity_does_not_grant_capability(self):
        from groups.capabilities import group_has_capability
        self.assign('isA__Business', enabled=False)
        self.assertFalse(group_has_capability(self.group, 'can__Offer'))

    def test_expired_capability_does_not_count(self):
        from groups.capabilities import group_has_capability
        self.assign('can__Offer', expires_at=timezone.now() - timedelta(seconds=1))
        self.assertFalse(group_has_capability(self.group, 'can__Offer'))

    def test_no_assignments_grant_nothing(self):
        from groups.capabilities import group_has_capability
        self.assertFalse(group_has_capability(self.group, 'can__Offer'))
        self.assertFalse(group_has_capability(self.group, 'has__Location'))

    def test_location_requires_its_own_assignment(self):
        from groups.capabilities import group_has_capability
        self.assign('has__Location')
        self.assertTrue(group_has_capability(self.group, 'has__Location'))
        self.assertFalse(group_has_capability(self.group, 'can__Offer'))

    def test_implications_are_direct_only(self):
        from groups.capabilities import group_has_capability
        intermediate = GroupDecorator.objects.create(code='can__IntermediateTest', category='capability', label='Intermediate')
        identity = GroupDecorator.objects.create(code='isA__IndirectTest', category='identity', label='Indirect')
        identity.implies.add(intermediate)
        intermediate.implies.add(GroupDecorator.objects.get(code='can__Offer'))
        self.assign('isA__IndirectTest')
        self.assertFalse(group_has_capability(self.group, 'can__Offer'))
