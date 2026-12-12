import httpx
from django.conf import settings
from django.core.cache import cache

from apps.billing.enums import VATCondition
from apps.company.models import Company, is_valid_tax_id, normalize_tax_id


class TaxLookupError(Exception):
    """Error controlado de consulta fiscal."""

    def __init__(self, code):
        """Conserva el tipo de falla sin datos del proveedor. @version 1.0"""
        self.code = code
        super().__init__(code)


def lookup_tax_id(value):
    """Consulta y normaliza un CUIT sin persistirlo en la base. @version 1.0"""
    cuit = normalize_tax_id(value)
    if not cuit or not cuit.isascii() or not is_valid_tax_id(cuit):
        raise ValueError("El CUIT informado no es válido.")
    if not settings.IDFISCAL_ENABLED or not settings.IDFISCAL_API_KEY:
        raise TaxLookupError("unavailable")
    key = f"tax-lookup:idfiscal:{cuit}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    try:
        response = httpx.get(
            f"https://idfiscal.com/v1/ar/cuit/{cuit}",
            headers={"X-API-Key": settings.IDFISCAL_API_KEY, "Accept": "application/json"},
            timeout=3.0, follow_redirects=False, trust_env=False,
        )
        if response.status_code == 404:
            raise TaxLookupError("not_found")
        if response.status_code == 429:
            raise TaxLookupError("rate_limit")
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or data.get("cuit") != cuit:
            raise ValueError
        for field in ("denominacion", "tipo_persona", "condicion_iva", "monotributo"):
            if data.get(field) is not None and not isinstance(data[field], str):
                raise ValueError
        name = data.get("denominacion")
        if name is not None and (not name.strip() or len(name) > 255):
            raise ValueError
        person_type = {"HUMANA": Company.Type.INDIVIDUAL, "JURIDICA": Company.Type.ORGANIZATION}.get(data.get("tipo_persona"))
        vat = {
            "RESPONSABLE_INSCRIPTO": VATCondition.REGISTERED_RESPONSIBLE,
            "MONOTRIBUTO": VATCondition.MONOTAX,
            "EXENTO": VATCondition.EXEMPT,
            "NO_ALCANZADO": VATCondition.NOT_SUBJECT,
        }.get(data.get("condicion_iva"))
        if data.get("condicion_iva") == "MONOTRIBUTO":
            if data.get("monotributo") in ("AL", "AV"):
                vat = VATCondition.SOCIAL_MONOTAX
            elif data.get("monotributo") in ("AT", "BT"):
                vat = VATCondition.PROMOTED_INDEPENDENT_WORKER
        result = {"tax_id": cuit, "legal_name": name, "type": person_type, "vat_condition": vat}
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise TaxLookupError("unavailable") from exc
    cache.set(key, result, 24 * 60 * 60)
    return result
