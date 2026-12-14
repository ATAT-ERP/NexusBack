import uuid
from unittest.mock import patch

import httpx
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APITestCase

from apps.company.tax_lookup import TaxLookupError, lookup_tax_id
from apps.users.models import User


CUIT = "30500010912"


def provider_response(data=None, status=200):
    """
    Construye una respuesta simulada de IDFiscal. 
    @version 1.0
    """
    if data is None:
        data = {"cuit": CUIT, "denominacion": "BANCO", "tipo_persona": "JURIDICA", "condicion_iva": "RESPONSABLE_INSCRIPTO"}
    return httpx.Response(status, json=data, request=httpx.Request("GET", "https://idfiscal.com/"))


@override_settings(IDFISCAL_ENABLED=True, IDFISCAL_API_KEY="test-key")
class TaxLookupTests(SimpleTestCase):
    """Verifica el servicio sin consumir el proveedor."""

    def setUp(self):
        """
        Aísla la caché entre casos. 
        @version 1.0
        """
        cache.clear()
        self.addCleanup(cache.clear)

    @patch("apps.company.tax_lookup.httpx.get")
    def test_validation_and_cache(self, get):
        """Normaliza, valida el dígito y reutiliza sólo resultados válidos. @version 1.0"""
        for invalid in ("30500010913", "123", "30/50001091/2", "３０５０００１０９１２"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                lookup_tax_id(invalid)
        get.assert_not_called()
        get.return_value = provider_response()
        expected = {"tax_id": CUIT, "legal_name": "BANCO", "type": "organization", "vat_condition": 1}
        with patch("apps.company.tax_lookup.cache.set", wraps=cache.set) as store:
            self.assertEqual(lookup_tax_id("30-50001091-2"), expected)
        store.assert_called_once_with(f"tax-lookup:idfiscal:{CUIT}", expected, 86400)
        self.assertEqual(lookup_tax_id(CUIT), expected)
        get.assert_called_once()
        self.assertEqual(get.call_args.kwargs["timeout"], 3.0)
        self.assertEqual(cache.get(f"tax-lookup:idfiscal:{CUIT}"), expected)

    @patch("apps.company.tax_lookup.httpx.get")
    def test_mapping_and_incomplete(self, get):
        """Mapea sólo condiciones respaldadas y tolera campos ausentes. @version 1.0"""
        for condition, mono, expected in (("RESPONSABLE_INSCRIPTO", None, 1), ("EXENTO", None, 4), ("MONOTRIBUTO", "A", 6), ("MONOTRIBUTO", "AL", 13), ("MONOTRIBUTO", "AT", 16), ("NO_ALCANZADO", None, 15), ("NO_INSCRIPTO", None, None), (None, None, None)):
            cache.clear()
            get.return_value = provider_response({"cuit": CUIT, "tipo_persona": "HUMANA", "condicion_iva": condition, "monotributo": mono})
            result = lookup_tax_id(CUIT)
            self.assertEqual(result["vat_condition"], expected)
            self.assertEqual(result["type"], "individual")
            self.assertIsNone(result["legal_name"])

    @patch("apps.company.tax_lookup.httpx.get")
    def test_failures_are_not_cached(self, get):
        """Rechaza errores HTTP, timeout y datos inválidos sin guardar resultados. @version 1.0"""
        for code, expected in ((404, "not_found"), (429, "rate_limit"), (401, "unavailable"), (500, "unavailable"), (302, "unavailable")):
            get.return_value = provider_response(status=code)
            with self.assertRaises(TaxLookupError) as caught:
                lookup_tax_id(CUIT)
            self.assertEqual(caught.exception.code, expected)
        for data in ({"cuit": "other"}, {"cuit": CUIT, "denominacion": 123}, []):
            get.return_value = provider_response(data)
            with self.assertRaises(TaxLookupError):
                lookup_tax_id(CUIT)
        get.side_effect = httpx.TimeoutException("private")
        with self.assertRaises(TaxLookupError):
            lookup_tax_id(CUIT)
        self.assertIsNone(cache.get(f"tax-lookup:idfiscal:{CUIT}"))

    @patch("apps.company.tax_lookup.httpx.get")
    def test_disabled_or_missing_key(self, get):
        """No consulta ni entrega caché cuando no está configurado. @version 1.0"""
        for settings in ({"IDFISCAL_ENABLED": False}, {"IDFISCAL_API_KEY": ""}):
            with self.settings(**settings), self.assertRaises(TaxLookupError):
                lookup_tax_id(CUIT)
        get.assert_not_called()


@override_settings(IDFISCAL_ENABLED=True, IDFISCAL_API_KEY="test-key")
class TaxLookupAPITests(APITestCase):
    """Comprueba acceso sin compañía y contrato HTTP."""

    def setUp(self):
        """Crea un usuario sin compañía y limpia los límites locales. @version 1.0"""
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = User.objects.create(id=uuid.uuid4(), email="taxlookup@example.com")

    @patch("apps.company.tax_lookup.httpx.get")
    def test_endpoint(self, get):
        """Exige autenticación, valida la entrada y entrega errores seguros. @version 1.0"""
        url = "/api/tax-lookup/"
        self.assertIn(self.client.get(url, {"cuit": CUIT}).status_code, (401, 403))
        self.client.force_authenticate(user=self.user)
        for query in ("", "?cuit=123", f"?cuit={CUIT}&cuit={CUIT}", f"?cuit={CUIT}&url=x"):
            self.assertEqual(self.client.get(url + query).status_code, 400)
        get.assert_not_called()
        get.return_value = provider_response()
        self.assertEqual(self.client.get(url, {"cuit": CUIT}).data["vat_condition"], 1)
        cache.clear()
        get.side_effect = httpx.ConnectError("secret")
        response = self.client.get(url, {"cuit": CUIT})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("secret", str(response.data))

    @patch("apps.company.tax_lookup.httpx.get")
    def test_local_rate_limit(self, get):
        """Limita solicitudes repetidas aun cuando se responden desde caché. @version 1.0"""
        self.client.force_authenticate(user=self.user)
        get.return_value = provider_response()
        for _ in range(25):
            self.assertEqual(self.client.get("/api/tax-lookup/", {"cuit": CUIT}).status_code, 200)
        self.assertEqual(self.client.get("/api/tax-lookup/", {"cuit": CUIT}).status_code, 429)
        get.assert_called_once()
