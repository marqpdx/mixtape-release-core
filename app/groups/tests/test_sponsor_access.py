from django.test import SimpleTestCase


class SharedSponsorAccessTests(SimpleTestCase):
    def test_bazaar_reuses_the_groups_helper(self):
        from bazaar.access import sponsor_roles as bazaar_roles
        from groups.access import sponsor_roles
        self.assertIs(bazaar_roles, sponsor_roles)
