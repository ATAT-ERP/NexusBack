from django.db import models


class Currency(models.TextChoices):
    """Monedas admitidas en comprobantes de Billing. @version 1.0"""

    ARS = "ARS"
    USD = "USD"
    EUR = "EUR"
    BRL = "BRL"


class ExchangeRateSource(models.TextChoices):
    """Origen de la cotización guardada en el comprobante. @version 1.0"""

    INTERNAL = "INTERNAL"
    FRANKFURTER = "FRANKFURTER"
    MANUAL = "MANUAL"
