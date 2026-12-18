"""SDK and API pins are explicit and identical across environments."""

from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from bazaar.payments.stripe_service import StripeService, StripeServiceError


class StripeConfigurationTests(SimpleTestCase):
    def test_dev_and_prod_pin_the_tested_sdk(self):
        root = Path(__file__).resolve().parents[2]
        for filename in ('requirements-dev.txt', 'requirements-prod.txt'):
            lines = (root / filename).read_text().splitlines()
            self.assertEqual([line for line in lines if line.startswith('stripe==')], ['stripe==14.2.0'])

    @override_settings(STRIPE_SECRET_KEY='sk_test_mock_only', STRIPE_API_VERSION='2025-12-15.clover')
    def test_api_version_is_set_from_settings(self):
        with patch('bazaar.payments.stripe_service.stripe') as sdk:
            self.assertIs(StripeService._get_stripe(), sdk)
            self.assertEqual(sdk.api_version, '2025-12-15.clover')

    @override_settings(STRIPE_SECRET_KEY='sk_test_mock_only', STRIPE_API_VERSION='')
    def test_empty_api_version_fails_closed(self):
        with self.assertRaises(StripeServiceError) as caught:
            StripeService._get_stripe()
        self.assertEqual(caught.exception.code, 'stripe_api_version_not_configured')
