from django.db import transaction
from rest_framework import generics, status
from rest_framework.response import Response

from apps.billing.models import CreditNoteInvoice
from apps.billing.serializers import (
    CreditNoteInvoiceCreateSerializer,
    CreditNoteInvoiceSerializer,
)
from apps.billing.views.credit_note import CompanyScopedCreditNoteChildView


def update_credit_note_currency(credit_note):
    """Sincroniza la moneda del borrador con su primera factura asociada. @version 1.0"""
    association = credit_note.credit_note_invoices.select_related("invoice").order_by("pk").first()
    invoice = association.invoice if association else None
    values = (invoice.currency, invoice.exchange_rate, invoice.exchange_rate_date, invoice.exchange_rate_source) if invoice else ("ARS", 1, None, "INTERNAL")
    fields = ("currency", "exchange_rate", "exchange_rate_date", "exchange_rate_source")
    for field, value in zip(fields, values):
        setattr(credit_note, field, value)
    credit_note.save(update_fields=fields)


class CompanyScopedCreditNoteInvoiceView(CompanyScopedCreditNoteChildView):
    """
    Limita las asociaciones a las de una Nota de Crédito de la Company
    autorizada.
    @version 1.0
    @author Uziel
    """

    serializer_class = CreditNoteInvoiceSerializer

    def get_queryset(self):
        """
        Retorna las asociaciones de la Nota de Crédito indicada en la URL.
        @version 1.1
        @author Uziel
        """
        return CreditNoteInvoice.objects.filter(credit_note=self.get_credit_note())


class CreditNoteInvoiceListCreateView(
    CompanyScopedCreditNoteInvoiceView, generics.ListAPIView
):
    """
    Lista las facturas asociadas a una Nota de Crédito y asocia nuevas de
    forma acumulativa mientras esté en borrador.
    @version 1.0
    @author Uziel
    """

    def post(self, request, *args, **kwargs):
        """
        Asocia todas las facturas del body o ninguna. Valida con la fila de
        la Nota de Crédito bloqueada para que dos asociaciones simultáneas
        no puedan mezclar receptores.
        @version 1.0
        @author Uziel
        """
        with transaction.atomic():
            credit_note = self.get_editable_credit_note()
            serializer = CreditNoteInvoiceCreateSerializer(
                data=request.data,
                context={**self.get_serializer_context(), "credit_note": credit_note},
            )
            serializer.is_valid(raise_exception=True)
            associations = CreditNoteInvoice.objects.bulk_create(
                CreditNoteInvoice(credit_note=credit_note, invoice=invoice)
                for invoice in serializer.validated_data["invoices"]
            )
            update_credit_note_currency(credit_note)
        return Response(
            self.get_serializer(associations, many=True).data,
            status=status.HTTP_201_CREATED,
        )


class CreditNoteInvoiceDetailView(
    CompanyScopedCreditNoteInvoiceView, generics.DestroyAPIView
):
    """
    Desasocia una factura de una Nota de Crédito en borrador. Los ítems de
    la asociación se eliminan en cascada.
    @version 1.0
    @author Uziel
    """

    def perform_destroy(self, instance):
        """Elimina la asociación y actualiza la moneda del borrador. @version 1.1"""
        with transaction.atomic():
            credit_note = self.get_editable_credit_note()
            instance.delete()
            update_credit_note_currency(credit_note)
