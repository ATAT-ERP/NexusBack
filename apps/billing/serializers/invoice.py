from decimal import Decimal

from rest_framework import serializers

from apps.billing.enums.currency import Currency, ExchangeRateSource
from apps.billing.models import Invoice, PointOfSale
from apps.billing.serializers.invoice_item import InvoiceItemSerializer
from apps.billing.serializers.invoice_tax import InvoiceTaxSerializer


class InvoiceSerializer(serializers.ModelSerializer):
    """
    Valida y expone un comprobante. Los totales, el detalle de tributos, el
    número, el estado y el snapshot del emisor son de solo lectura: los
    calcula el backend.
    @version 1.2
    @author Uziel
    """

    point_of_sale_number = serializers.CharField(
        source="point_of_sale.formatted_number", read_only=True
    )
    formatted_number = serializers.CharField(read_only=True)
    invoice_type_display = serializers.CharField(
        source="get_invoice_type_display", read_only=True
    )
    concept_display = serializers.CharField(
        source="get_concept_display", read_only=True
    )
    items = InvoiceItemSerializer(many=True, read_only=True)
    taxes = InvoiceTaxSerializer(many=True, read_only=True)

    class Meta:
        model = Invoice
        fields = (
            "id",
            "point_of_sale",
            "point_of_sale_number",
            "invoice_type",
            "invoice_type_display",
            "status",
            "number",
            "formatted_number",
            "issue_date",
            "concept",
            "concept_display",
            "service_date_from",
            "service_date_to",
            "due_date",
            "currency",
            "exchange_rate",
            "exchange_rate_date",
            "exchange_rate_source",
            "receiver_name",
            "receiver_vat_condition",
            "receiver_document_type",
            "receiver_document_number",
            "receiver_address",
            "items",
            "net_taxed",
            "net_untaxed",
            "net_exempt",
            "vat_amount",
            "taxes",
            "total",
            "issuer_legal_name",
            "issuer_tax_id",
            "issuer_address",
            "issuer_vat_condition",
            "issuer_gross_income",
            "issuer_activity_start_date",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "status",
            "number",
            "issue_date",
            "net_taxed",
            "net_untaxed",
            "net_exempt",
            "vat_amount",
            "total",
            "issuer_legal_name",
            "issuer_tax_id",
            "issuer_address",
            "issuer_vat_condition",
            "issuer_gross_income",
            "issuer_activity_start_date",
            "created_at",
            "updated_at",
        )

    def get_fields(self):
        """
        Limita point_of_sale a los puntos de venta del fiscal profile del
        contexto, para que uno inexistente y uno ajeno respondan igual.
        @version 1.0
        @author Uziel
        """
        fields = super().get_fields()
        fields["point_of_sale"].queryset = PointOfSale.objects.filter(
            fiscal_profile=self.context["fiscal_profile"]
        )
        return fields

    def validate(self, attrs):
        """Exige cotización completa y coherente al cambiar de moneda. @version 1.0"""
        instance = self.instance
        currency = attrs.get("currency", instance.currency if instance else Currency.ARS)
        changed = currency != (instance.currency if instance else Currency.ARS)
        fields = ("exchange_rate", "exchange_rate_date", "exchange_rate_source")
        if changed and currency != Currency.ARS and any(field not in attrs for field in fields):
            raise serializers.ValidationError({"exchange_rate": "Indique cotización, fecha y origen para la nueva moneda."})
        if changed and currency == Currency.ARS:
            for field, value in (("exchange_rate", Decimal("1")), ("exchange_rate_date", None), ("exchange_rate_source", ExchangeRateSource.INTERNAL)):
                attrs.setdefault(field, value)
        rate = attrs.get("exchange_rate", instance.exchange_rate if instance else Decimal("1"))
        rate_date = attrs.get("exchange_rate_date", instance.exchange_rate_date if instance else None)
        source = attrs.get("exchange_rate_source", instance.exchange_rate_source if instance else ExchangeRateSource.INTERNAL)
        if rate is None or not rate.is_finite() or rate <= 0:
            raise serializers.ValidationError({"exchange_rate": "La cotización debe ser positiva y finita."})
        if currency == Currency.ARS:
            if rate != 1 or source != ExchangeRateSource.INTERNAL or rate_date is not None:
                raise serializers.ValidationError({"exchange_rate": "ARS requiere cotización 1, origen INTERNAL y fecha vacía."})
        elif rate_date is None or source not in (ExchangeRateSource.MANUAL, ExchangeRateSource.FRANKFURTER):
            raise serializers.ValidationError({"exchange_rate": "Indique fecha y origen MANUAL o FRANKFURTER."})
        return attrs
