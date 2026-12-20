from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from commons.leaf_services import LeafServiceError, close_leaf
from commons.models import CommonsItem, Leaf
from groups.models import Group, GroupDecorator, GroupHasDecorator
from tapestry.models import Location, Place


class ShopPlaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username='place-owner')
        cls.group = Group.objects.create(title='Place shop', group_type='community', sponsor=cls.user)
        cls.place = Place.objects.create(name='Shop', location=Location.objects.create(address='Shop address'))
        cls.other = Place.objects.create(name='Second', location=Location.objects.create(address='Second address'))

    def test_only_one_live_entry_per_sponsor_and_place(self):
        CommonsItem.objects.create(sponsor=self.group, place=self.place, title='First')
        with self.assertRaises(IntegrityError), transaction.atomic():
            CommonsItem.objects.create(sponsor=self.group, place=self.place, title='Duplicate')

    def test_group_leaf_gets_its_shop_place(self):
        CommonsItem.objects.create(sponsor=self.group, place=self.place)
        leaf = Leaf.objects.create(author=self.user, sponsor=self.group)
        close_leaf(leaf=leaf)
        leaf.refresh_from_db()
        self.assertEqual(leaf.place, self.place)

    def test_no_or_several_map_entries_refuse_clearly(self):
        leaf = Leaf.objects.create(author=self.user, sponsor=self.group)
        with self.assertRaises(LeafServiceError):
            close_leaf(leaf=leaf)
        CommonsItem.objects.create(sponsor=self.group, place=self.place)
        CommonsItem.objects.create(sponsor=self.group, place=self.other, title='Other')
        with self.assertRaises(LeafServiceError):
            close_leaf(leaf=leaf)

    def test_member_leaf_still_needs_an_explicit_place(self):
        CommonsItem.objects.create(sponsor=self.user, place=self.place)
        with self.assertRaises(LeafServiceError):
            close_leaf(leaf=Leaf.objects.create(author=self.user))

    def test_public_location_cannot_use_a_shared_place(self):
        GroupHasDecorator.objects.create(group=self.group,
            decorator=GroupDecorator.objects.get(code='has__Location'))
        CommonsItem.objects.create(sponsor=self.user, place=self.place)
        with self.assertRaises(ValidationError):
            CommonsItem.objects.create(sponsor=self.group, place=self.place)

    def test_other_sponsor_cannot_reuse_a_public_shops_place(self):
        GroupHasDecorator.objects.create(group=self.group,
            decorator=GroupDecorator.objects.get(code='has__Location'))
        CommonsItem.objects.create(sponsor=self.group, place=self.place)
        with self.assertRaises(ValidationError):
            CommonsItem.objects.create(sponsor=self.user, place=self.place)
