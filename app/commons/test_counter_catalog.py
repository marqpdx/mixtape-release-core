from datetime import timedelta
from django.utils import timezone
from commons.test_leaf_gallery import LeafGalleryTests
from commons.models import Leaf
from writing.models import LeafPlacement
from django.contrib.contenttypes.models import ContentType
from groups.models import Group


class CounterCatalogTests(LeafGalleryTests):
    def test_authorized_slug_catalog_states_and_filter(self):
        draft = self.create(self.pairs[:1]).data
        published = self.create(self.pairs[:3], publish=True).data
        scheduled = self.create(self.pairs[:1], publish=True).data
        LeafPlacement.objects.create(leaf_id=scheduled['id'], placed_by=self.owner,
            target_content_type=ContentType.objects.get_for_model(Group), target_object_id=self.group.pk,
            status='scheduled', scheduled_for=timezone.now() + timedelta(days=1))
        path = '/api/commons/groups/gallery-shop/catalog'
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, response.content)
        states = {row['id']: row['state'] for row in response.data['results']}
        self.assertEqual(states[str(draft['id'])], 'draft')
        self.assertEqual(states[str(published['id'])], 'placed')
        self.assertEqual(states[str(scheduled['id'])], 'scheduled')
        row = next(row for row in response.data['results'] if row['id'] == published['id'])
        self.assertEqual(len(row['images']), 3)
        self.assertIn('placements', row)
        self.assertEqual(len(self.client.get(path + '?state=draft').data['results']), 1)
        page = self.client.get(path + '?page_size=1')
        self.assertEqual(len(page.data['results']), 1)
        self.assertIsNotNone(page.data['next'])
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get(path).status_code, 200)
        self.assertEqual(self.client.get(path + '?state=unknown').status_code, 400)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(path).status_code, 403)

    def test_ambiguous_slug_fails_closed(self):
        Group.objects.create(sponsor=self.other, title='Other shop', slug='gallery-shop', group_type='community')
        self.assertEqual(self.client.get('/api/commons/groups/gallery-shop/catalog').status_code, 404)
