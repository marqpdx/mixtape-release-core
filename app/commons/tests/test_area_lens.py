from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from commons.models import Leaf
from tapestry.models import Location, Place


@override_settings(COMMONS_DEFAULT_AREA='portland', COMMONS_AREAS={
    'portland': {'name': 'Test Portland', 'centre': [45.5, -122.6],
                 'bounds': [[45.0, -123.0], [46.0, -122.0]]},
})
class AreaLensTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user = get_user_model().objects.create_user(username='area-writer')
        for name, lat, private in [('inside', 45.5, False), ('outside', 48.0, False), ('private', 45.5, True)]:
            place = Place.objects.create(name=name, location=Location.objects.create(latitude=lat, longitude=-122.6))
            Leaf.objects.create(author=user, caption=name, state='closed', place=place,
                                visibility='private' if private else 'public')

    def test_lens_filters_through_place_location_and_keeps_private_leaves_out(self):
        from commons.lenses import area_leaves
        self.assertEqual(list(area_leaves().values_list('caption', flat=True)), ['inside'])

    def test_public_lens_endpoint_uses_the_same_bounds(self):
        response = APIClient().get('/api/commons/lens')
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        items = data['results'] if isinstance(data, dict) else data
        self.assertEqual([item['caption'] for item in items], ['inside'])

    @override_settings(COMMONS_AREAS={'portland': {'placeholder': True}})
    def test_placeholder_area_cannot_publish_an_unbounded_lens(self):
        from commons.lenses import area_leaves
        self.assertFalse(area_leaves().exists())
