from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, transaction

from bazaar.models import BazaarOffering
from bazaar.test_access import BazaarFixtures
from commons.models import Leaf
from groups.models import Group, GroupDecorator, GroupHasDecorator
from writing.models import LeafPlacement


class OfferingReaderTests(BazaarFixtures):
    def setUp(self):
        super().setUp()
        self.leaf = Leaf.objects.create(author=self.owner, sponsor=self.group)
        self.leaf_ct = ContentType.objects.get_for_model(Leaf)
        self.offering.asset_content_type = self.leaf_ct
        self.offering.asset_object_id = self.leaf.pk
        self.offering.status = 'active'
        self.offering.quantity_available = 1
        self.offering.save()

    def make_second(self):
        return BazaarOffering.objects.create(sponsor=self.group, title='Second offer', shape='product',
            asset_content_type=self.leaf_ct, asset_object_id=self.leaf.pk)

    def test_only_one_live_offering_per_asset_even_for_drafts(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_second()

    def test_archived_and_deleted_offerings_do_not_block_a_new_offer(self):
        self.offering.status = 'archived'
        self.offering.save()
        second = self.make_second()
        second.deleted_at = self.offering.updated_at
        second.save()
        self.assertIsNotNone(self.make_second().pk)

    def test_registered_reader_makes_product_cards_and_omits_buyer_details(self):
        GroupHasDecorator.objects.create(group=self.group, decorator=GroupDecorator.objects.get(code='can__Offer'))
        for leaf in (self.leaf, Leaf.objects.create(author=self.owner, sponsor=self.group)):
            LeafPlacement.objects.create(leaf=leaf, placed_by=self.owner,
                target_content_type=ContentType.objects.get_for_model(Group), target_object_id=self.group.pk)
        response = self.client.get(f'/api/commons/shopfronts/{self.group.slug}')
        self.assertEqual(response.status_code, 200, response.content)
        leaves = [placement['leaf'] for placement in response.data['placements']]
        product = next(leaf for leaf in leaves if leaf['card_type'] == 'product')
        self.assertEqual(product['offering'], {'slug': self.offering.slug, 'price': 2500, 'currency': 'USD',
                                               'availability': 'available', 'fulfilment_options': ['pickup']})
        self.assertTrue(any(leaf['card_type'] == 'post' for leaf in leaves))

    def test_private_draft_archived_or_sponsor_mismatch_is_not_public_commerce(self):
        from commons.read import offering_for_leaf
        for field, value in (('visibility', 'private'), ('status', 'draft'), ('status', 'archived')):
            original = getattr(self.offering, field)
            setattr(self.offering, field, value)
            self.offering.save()
            self.assertIsNone(offering_for_leaf(self.leaf))
            setattr(self.offering, field, original)
        self.offering.sponsor = self.owner
        self.offering.save()
        self.assertIsNone(offering_for_leaf(self.leaf))

    def test_public_projection_strips_provider_and_buyer_fields(self):
        from commons.read import register_offering_reader, offering_for_leaf
        from bazaar.read import offering_for_asset
        try:
            register_offering_reader(lambda leaf: {
                'price': 2500, 'currency': 'USD', 'availability': 'available',
                'slug': 'public-piece', 'fulfilment_options': ['pickup'],
                'stripe_account': 'acct_private', 'buyer_email': 'private@example.test',
            })
            public = offering_for_leaf(self.leaf)
            self.assertEqual(set(public), {'price', 'currency', 'availability', 'slug', 'fulfilment_options'})
            self.assertNotIn('stripe_account', public)
            self.assertNotIn('buyer_email', public)
        finally:
            register_offering_reader(offering_for_asset)
