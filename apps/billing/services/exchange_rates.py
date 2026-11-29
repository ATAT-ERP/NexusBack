from datetime import date
from decimal import Decimal, InvalidOperation

import httpx
from django.core.cache import cache
from django.utils import timezone


CURRENCIES = ("ARS", "USD", "EUR", "BRL")
BASE_URL = "https://api.frankfurter.dev/v2/rate"


class ExchangeRateUnavailable(Exception):
    """Indica que no se pudo obtener una cotización válida."""


def get_exchange_rate(currency):
    """
    Obtiene una cotización referencial en ARS, con caché por moneda.
    @version 1.0
    @author Agustin
    """
    if currency not in CURRENCIES:
        raise ValueError("Moneda no admitida.")
    if currency == "ARS":
        return {"currency": "ARS", "target_currency": "ARS", "rate": Decimal("1"),
                "date": timezone.localdate(), "source": "INTERNAL", "reference": True}

    key = f"exchange-rate:frankfurter:{currency}:ARS"
    cached = cache.get(key)
    if cached is not None:
        return cached

    try:
        response = httpx.get(
            f"{BASE_URL}/{currency}/ARS", timeout=5.0, follow_redirects=False,
            trust_env=False, headers={"Accept": "application/json"},
        )
        response.raise_for_status()
        data = response.json(parse_float=Decimal, parse_int=Decimal)
        if not isinstance(data, dict) or data.get("base") != currency or data.get("quote") != "ARS":
            raise ValueError("Par de monedas inválido")
        raw_rate = data["rate"]
        if isinstance(raw_rate, bool) or not isinstance(raw_rate, (Decimal, str)):
            raise ValueError("Cotización inválida")
        rate = Decimal(raw_rate)
        if not rate.is_finite() or rate <= 0:
            raise ValueError("Cotización inválida")
        raw_date = data["date"]
        if not isinstance(raw_date, str) or len(raw_date) != 10:
            raise ValueError("Fecha inválida")
        rate_date = date.fromisoformat(raw_date)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, InvalidOperation, OverflowError) as exc:
        raise ExchangeRateUnavailable from exc

    result = {"currency": currency, "target_currency": "ARS", "rate": rate,
              "date": rate_date, "source": "FRANKFURTER", "reference": True}
    cache.set(key, result, 60 * 60)
    return result
