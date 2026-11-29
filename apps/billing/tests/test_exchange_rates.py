import uuid
from decimal import Decimal
from unittest.mock import patch

import httpx
from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from apps.billing.services.exchange_rates import ExchangeRateUnavailable, get_exchange_rate
from apps.users.models import User


def provider_response(currency="USD", body=None, status=200):
    """Construye una respuesta HTTP de Frankfurter para las pruebas.

    @version 1.0
    """
    request = httpx.Request("GET", f"https://api.frankfurter.dev/v2/rate/{currency}/ARS")
    if body is None:
        body = f'{{"base":"{currency}","quote":"ARS","rate":1500.123456789,"date":"2025-01-03"}}'
    return httpx.Response(status, content=body, request=request)


class ExchangeRateServiceTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    @patch("apps.billing.services.exchange_rates.httpx.get")
    def test_rates_cache_and_request_security(self, get):
        for currency in ("USD", "EUR", "BRL"):
            get.return_value = provider_response(currency)
            rate = get_exchange_rate(currency)
            self.assertEqual(rate["rate"], Decimal("1500.123456789"))
            self.assertEqual(rate["date"].isoformat(), "2025-01-03")
            self.assertEqual(rate["source"], "FRANKFURTER")
            self.assertEqual(get_exchange_rate(currency), rate)
            self.assertEqual(get.call_args.args, (f"https://api.frankfurter.dev/v2/rate/{currency}/ARS",))
            self.assertEqual(get.call_args.kwargs, {"timeout": 5.0, "follow_redirects": False, "trust_env": False, "headers": {"Accept": "application/json"}})
        self.assertEqual(get.call_count, 3)

    @patch("apps.billing.services.exchange_rates.httpx.get")
    def test_cache_expires_after_one_hour(self, get):
        get.return_value = provider_response()
        with patch("django.core.cache.backends.base.time.time", return_value=1000) as clock:
            get_exchange_rate("USD")
            clock.return_value = 4599
            get_exchange_rate("USD")
            self.assertEqual(get.call_count, 1)
            clock.return_value = 4600
            get_exchange_rate("USD")
            self.assertEqual(get.call_count, 2)

    @patch("apps.billing.services.exchange_rates.httpx.get")
    def test_internal_rate_and_invalid_currency(self, get):
        result = get_exchange_rate("ARS")
        self.assertEqual(result["rate"], Decimal("1"))
        self.assertEqual(result["source"], "INTERNAL")
        with self.assertRaises(ValueError):
            get_exchange_rate("USD/../../evil")
        get.assert_not_called()

    @patch("apps.billing.services.exchange_rates.httpx.get")
    def test_invalid_responses_are_not_cached(self, get):
        bodies = [
            'not json', '{}', '[]',
            '{"base":"EUR","quote":"ARS","rate":1,"date":"2025-01-03"}',
            '{"base":"USD","quote":"USD","rate":1,"date":"2025-01-03"}',
            *[f'{{"base":"USD","quote":"ARS","rate":{value},"date":"2025-01-03"}}' for value in ('0', '-1', '"NaN"', '"Infinity"', '"bad"', 'true', 'null')],
            '{"base":"USD","quote":"ARS","rate":1,"date":"2025-02-30"}',
        ]
        for body in bodies:
            with self.subTest(body=body):
                get.return_value = provider_response(body=body)
                with self.assertRaises(ExchangeRateUnavailable):
                    get_exchange_rate("USD")
                self.assertIsNone(cache.get("exchange-rate:frankfurter:USD:ARS"))
        get.return_value = provider_response()
        self.assertEqual(get_exchange_rate("USD")["rate"], Decimal("1500.123456789"))

    @patch("apps.billing.services.exchange_rates.httpx.get")
    def test_external_failures(self, get):
        for error in (httpx.TimeoutException("timeout"), httpx.ConnectError("DNS or TLS")):
            get.side_effect = error
            with self.assertRaises(ExchangeRateUnavailable):
                get_exchange_rate("USD")
        get.side_effect = None
        for code in (302, 404, 429, 500):
            get.return_value = provider_response(status=code)
            with self.subTest(code=code), self.assertRaises(ExchangeRateUnavailable):
                get_exchange_rate("USD")


class ExchangeRateAPITests(APITestCase):
    url = "/api/billing/exchange-rates/"

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = User.objects.create(id=uuid.uuid4(), email="rates@example.com")

    @patch("apps.billing.services.exchange_rates.httpx.get")
    def test_authenticated_response_and_shared_cache(self, get):
        get.return_value = provider_response()
        self.client.force_authenticate(user=self.user)
        response = self.client.get(self.url, {"currency": "USD"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {"currency": "USD", "target_currency": "ARS", "rate": "1500.123456789", "date": "2025-01-03", "source": "FRANKFURTER", "reference": True})
        other = User.objects.create(id=uuid.uuid4(), email="other-rates@example.com")
        self.client.force_authenticate(user=other)
        self.assertEqual(self.client.get(self.url, {"currency": "USD"}).status_code, 200)
        get.assert_called_once()

    @patch("apps.billing.services.exchange_rates.httpx.get")
    def test_validation_authentication_and_unavailability(self, get):
        self.assertIn(self.client.get(self.url, {"currency": "USD"}).status_code, (401, 403))
        self.client.force_authenticate(user=self.user)
        for query in ("", "?currency=XYZ", "?currency=USD&url=https://evil.example", "?currency=USD&currency=EUR"):
            self.assertEqual(self.client.get(self.url + query).status_code, 400)
        get.assert_not_called()
        self.assertEqual(self.client.get(self.url, {"currency": "ARS"}).data["source"], "INTERNAL")
        get.side_effect = httpx.ConnectError("secret")
        response = self.client.get(self.url, {"currency": "USD"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("secret", str(response.data))
