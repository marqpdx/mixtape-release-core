"""Sponsor and Counter permission regressions (no external services)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from bazaar.constants import OrderStatus
from bazaar.models import BazaarOffering, BazaarOrder
from groups.models import Group, GroupMembership


class BazaarFixtures(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(username='bazaar-owner', email='owner@example.test')
        cls.admin = User.objects.create_user(username='bazaar-admin')
        cls.member = User.objects.create_user(username='bazaar-member')
        cls.buyer = User.objects.create_user(username='bazaar-buyer')
        cls.group = Group.objects.create(title='Test shop', group_type='community', sponsor=cls.owner)
        cls.user_ct = ContentType.objects.get_for_model(User)
        for user, roles in ((cls.owner, ['owner']), (cls.admin, ['admin']), (cls.member, ['member'])):
            GroupMembership.objects.create(
                group=cls.group, member_content_type=cls.user_ct,
                member_object_id=user.pk, roles=roles,
            )
        cls.offering = BazaarOffering.objects.create(
            title='Test piece', sponsor=cls.group, shape='product', price_amount=2500,
        )
        cls.order = BazaarOrder.objects.create(offering=cls.offering, buyer=cls.buyer, amount=2500)

    def setUp(self):
        self.client = APIClient()


class SponsorAccessTests(BazaarFixtures):
    def test_roles_use_member_gfk_and_are_a_set(self):
        from bazaar.access import sponsor_roles
        self.assertEqual(sponsor_roles(self.admin, self.group), {'member', 'admin'})
        self.assertEqual(sponsor_roles(self.buyer, self.group), set())

    def test_owner_only_sales_and_individual_sponsor(self):
        from bazaar.access import can_manage_sales, is_sponsor_admin
        self.assertTrue(can_manage_sales(self.owner, self.group))
        self.assertFalse(can_manage_sales(self.admin, self.group))
        self.assertFalse(can_manage_sales(self.member, self.group))
        self.assertTrue(is_sponsor_admin(self.admin, self.group))
        self.assertTrue(can_manage_sales(self.owner, self.owner))
        self.assertFalse(can_manage_sales(self.admin, self.owner))
        self.assertFalse(can_manage_sales(AnonymousUser(), self.group))

    def test_ineligible_memberships_have_no_roles(self):
        from bazaar.access import sponsor_roles
        membership = self.group.memberships.get(member_object_id=self.owner.pk)
        for field, value in (('is_active', False), ('is_pending', True), ('is_banned', True),
                             ('is_evicted', True), ('deleted_at', timezone.now())):
            with self.subTest(field=field):
                original = getattr(membership, field)
                setattr(membership, field, value)
                membership.save(update_fields=[field])
                self.assertEqual(sponsor_roles(self.owner, self.group), set())
                setattr(membership, field, original)
                membership.save(update_fields=[field])

    def test_group_admin_can_edit_offering_but_member_cannot(self):
        for user, expected in ((self.admin, 200), (self.owner, 200), (self.member, 403)):
            self.client.force_authenticate(user)
            response = self.client.patch(f'/api/bazaar/offerings/{self.offering.pk}',
                                         {'title': 'Edited piece'}, format='json')
            self.assertEqual(response.status_code, expected, response.content)

    def test_owner_alone_sees_group_orders_in_both_vendor_lists(self):
        for user, count in ((self.owner, 1), (self.admin, 0), (self.member, 0)):
            self.client.force_authenticate(user)
            for path in ('/api/bazaar/orders?view=vendor', '/api/bazaar/vendor/orders'):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200, response.content)
                data = response.json()
                self.assertEqual(len(data.get('results', [])) if isinstance(data, dict) else len(data), count)

    def test_owner_can_refund_admin_cannot(self):
        with patch('bazaar.payments.views.StripeService.create_refund', return_value={'refund_id': 're_test'}) as refund:
            for user, expected in ((self.admin, 403), (self.owner, 200)):
                self.client.force_authenticate(user)
                response = self.client.post('/api/bazaar/payments/refund', {'order_id': str(self.order.pk)})
                self.assertEqual(response.status_code, expected, response.content)
            refund.assert_called_once()

    def test_buyer_cannot_confirm_their_own_paid_order(self):
        self.client.force_authenticate(self.buyer)
        response = self.client.post(f'/api/bazaar/orders/{self.order.pk}/action', {'action': 'confirm'})
        self.assertEqual(response.status_code, 403, response.content)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, OrderStatus.PENDING)

    def test_owner_can_read_group_payment_status_admin_cannot(self):
        self.order.stripe_payment_intent_id = 'pi_access'
        self.order.save()
        with patch('bazaar.payments.views.StripeService.retrieve_payment_intent', return_value={'status': 'pending'}):
            for user, expected in ((self.owner, 200), (self.admin, 403), (self.buyer, 200)):
                self.client.force_authenticate(user)
                response = self.client.get('/api/bazaar/payments/intent/pi_access')
                self.assertEqual(response.status_code, expected, response.content)
