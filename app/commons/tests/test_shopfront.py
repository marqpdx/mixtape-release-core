from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from rest_framework.test import APIClient

from commons.models import CommonsItem, Leaf
from groups.models import Group, GroupDecorator, GroupHasDecorator
from tapestry.models import Location, Place
from writing.models import LeafPlacement


class ShopfrontTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username='shopfront-owner')
        cls.group = Group.objects.create(title='The Shop', slug='the-shop', group_type='community', sponsor=cls.user)
        cls.ct = ContentType.objects.get_for_model(Group)
        cls.place = Place.objects.create(name='Shop Place', hours='Tue–Sat 11–6',
            location=Location.objects.create(address='Shop address'))
        CommonsItem.objects.create(sponsor=cls.group, place=cls.place)
        cls.leaf = Leaf.objects.create(author=cls.user, sponsor=cls.group, body_text='Shop post')
        cls.placement = LeafPlacement.objects.create(leaf=cls.leaf, placed_by=cls.user,
            target_content_type=cls.ct, target_object_id=cls.group.pk)

    def setUp(self):
        self.client = APIClient()

    def enable(self, code):
        GroupHasDecorator.objects.create(group=self.group, decorator=GroupDecorator.objects.get(code=code))

    def read(self):
        return self.client.get('/api/commons/shopfronts/the-shop')

    def test_capability_is_required_and_default_cards_are_posts(self):
        self.assertEqual(self.read().status_code, 404)
        self.enable('can__Offer')
        response = self.read()
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data['header']['name'], 'The Shop')
        self.assertEqual(data['placements'][0]['leaf']['card_type'], 'post')
        self.assertIsNone(data['placements'][0]['leaf']['offering'])

    def test_business_identity_grants_offer_without_granting_location(self):
        self.enable('isA__Business')
        data = self.read().json()
        self.assertEqual(data['header']['name'], 'The Shop')
        self.assertNotIn('address', data['place'])
        self.assertNotIn('hours', data['place'])

    def test_address_and_hours_require_location_capability(self):
        self.enable('can__Offer')
        self.enable('has__Location')
        data = self.read().json()
        self.assertEqual(data['place']['address'], 'Shop address')
        self.assertEqual(data['place']['hours'], 'Tue–Sat 11–6')

    def test_enabling_location_on_a_previously_shared_place_cannot_publish_it(self):
        CommonsItem.objects.create(sponsor=self.user, place=self.place)
        self.enable('can__Offer')
        self.enable('has__Location')
        response = self.read()
        self.assertEqual(response.status_code, 404)
        self.assertNotIn('Shop address', str(response.content))

    def test_private_and_unsponsored_injected_posts_are_not_public(self):
        self.enable('can__Offer')
        for sponsor, visibility in ((self.group, 'private'), (self.user, 'public')):
            leaf = Leaf.objects.create(author=self.user, sponsor=sponsor, visibility=visibility)
            LeafPlacement.objects.create(leaf=leaf, placed_by=self.user,
                target_content_type=self.ct, target_object_id=self.group.pk)
        self.assertEqual(len(self.read().json()['placements']), 1)

    def test_read_hook_returns_only_commerce_fields(self):
        from commons import read
        self.enable('can__Offer')
        with patch.object(read, '_offering_reader', return_value={
            'price': 2500, 'currency': 'USD', 'availability': 'available', 'buyer_email': 'must-not-leak',
        }):
            data = self.read().json()
        leaf = data['placements'][0]['leaf']
        self.assertEqual(leaf['card_type'], 'product')
        self.assertEqual(set(leaf['offering']), {'price', 'currency', 'availability'})
        self.assertNotIn('must-not-leak', str(data))

    def test_ambiguous_slug_never_selects_an_arbitrary_shop(self):
        self.enable('can__Offer')
        other = get_user_model().objects.create_user(username='other-shop-sponsor')
        Group.objects.create(title='Other shop', slug='the-shop', group_type='community', sponsor=other)
        self.assertEqual(self.read().status_code, 404)

    def test_target_group_strip_uses_emblem_or_neutral_colours(self):
        from identity.models import EmblemAvatar, EmblemAvatarType
        from writing.api.serializers import LeafPlacementSerializer
        neutral = LeafPlacementSerializer(self.placement).data['group_strip']
        self.assertEqual(neutral['name'], 'The Shop')
        engine = EmblemAvatarType.objects.create(engine='test-shopfront', style='test', label='Test')
        self.group.emblem = EmblemAvatar.objects.create(type=engine, sponsor=self.group,
            fg='#112233', bg='#ddeeff', palette=['#112233'])
        self.group.save()
        self.placement.target = self.group
        strip = LeafPlacementSerializer(self.placement).data['group_strip']
        self.assertEqual(strip['fg'], '#112233')
        self.assertEqual(strip['palette'], ['#112233'])

    def test_strip_belongs_to_the_target_not_the_leaf_sponsor(self):
        from writing.api.serializers import LeafPlacementSerializer
        other = Group.objects.create(title='Other target', group_type='community', sponsor=self.user)
        placement = LeafPlacement.objects.create(leaf=self.leaf, placed_by=self.user,
            target_content_type=self.ct, target_object_id=other.pk)
        self.assertEqual(LeafPlacementSerializer(placement).data['group_strip']['name'], 'Other target')

    def test_group_category_filters_the_gallery(self):
        from classifications.models import Category, ClassificationUsage
        self.enable('can__Offer')
        category = Category.objects.create(title='Vintage', slug='vintage', sponsor=self.group)
        category_ct = ContentType.objects.get_for_model(Category)
        for obj in (self.group, self.leaf):
            ClassificationUsage.objects.create(
                classification_client_content_type=ContentType.objects.get_for_model(obj),
                classification_client_object_id=str(obj.pk), classification_content_type=category_ct,
                classification_object_id=category.pk,
            )
        self.assertEqual(len(self.client.get('/api/commons/shopfronts/the-shop?category=vintage').json()['placements']), 1)
        self.assertEqual(self.client.get('/api/commons/shopfronts/the-shop?category=unknown').json()['placements'], [])

    def test_empty_hook_is_a_post_and_registration_accepts_a_reader(self):
        from commons import read
        with patch.object(read, '_offering_reader', None):
            self.assertIsNone(read.offering_for_leaf(self.leaf))
            read.register_offering_reader(lambda leaf: {'price': 0, 'currency': 'USD', 'availability': 'available'})
            self.assertEqual(read.offering_for_leaf(self.leaf)['price'], 0)

    def test_hook_cannot_smuggle_structured_buyer_data_in_a_commerce_field(self):
        from commons import read
        with patch.object(read, '_offering_reader', return_value={
            'price': 2500, 'currency': 'USD', 'availability': {'buyer_email': 'must-not-leak'},
        }):
            self.assertIsNone(read.offering_for_leaf(self.leaf))
