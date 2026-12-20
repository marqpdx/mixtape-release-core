from django.test import TestCase
from tapestry.models import Location, Place


class PlaceHoursTests(TestCase):
    def test_hours_belong_to_the_tenant_and_keep_the_owners_words(self):
        location = Location.objects.create(address='Shared location')
        first = Place.objects.create(name='Shop one', location=location, hours='Tue–Sat 11–6; back door after 5')
        second = Place.objects.create(name='Shop two', location=location)
        first.refresh_from_db()
        self.assertEqual(first.hours, 'Tue–Sat 11–6; back door after 5')
        self.assertEqual(second.hours, '')
