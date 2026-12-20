from datetime import date
from decimal import Decimal
from unittest.mock import patch

from apps.accounting.enums import EntryOrigin, EntryStatus
from apps.accounting.models import JournalEntry
from apps.billing.enums.invoice import InvoiceStatus
from apps.billing.enums.tax import TaxTreatment, VATRate
from apps.billing.models import CreditNote, CreditNoteInvoice, CreditNoteItem
from apps.billing.services.issuing import issue_credit_note, issue_invoice
from apps.billing.tests.test_invoice_issue import InvoiceFlowTestCase


class BillingHistoryTests(InvoiceFlowTestCase):
    """Comprueba el dashboard usando emisiones reales de Billing. @version 1.0"""

    def emit_invoice(self, day):
        """Emite una factura con asiento real en la fecha elegida. @version 1.0"""
        invoice = self.make_invoice()
        with patch("apps.billing.services.issuing.timezone.localdate", return_value=day):
            issue_invoice(invoice)
        invoice.refresh_from_db()
        return invoice

    def emit_credit(self, invoice, day, price):
        """Emite una nota con un ítem asociado a la factura. @version 1.0"""
        note = CreditNote.objects.create(point_of_sale=self.point_of_sale, credit_note_type=8)
        association = CreditNoteInvoice.objects.create(credit_note=note, invoice=invoice)
        CreditNoteItem.objects.create(credit_note_invoice=association, description="Crédito",
            quantity=Decimal("1"), unit_price=Decimal(price), tax_treatment=TaxTreatment.TAXED,
            vat_rate=VATRate.TWENTY_ONE)
        with patch("apps.billing.services.issuing.timezone.localdate", return_value=day):
            issue_credit_note(note)
        invoice.refresh_from_db()
        note.refresh_from_db()
        return note

    def analytics(self, day):
        """Consulta la empresa con una fecha de negocio fija. @version 1.0"""
        with patch("apps.dashboard.queries.business_date", return_value=day):
            response = self.client.get("/api/dashboard/analytics/", {"company_id": self.company.id})
        self.assertEqual(response.status_code, 200)
        return response.data

    def test_partial_credit_after_real_emission(self):
        """Mantiene la factura emitida y descuenta el crédito parcial. @version 1.0"""
        invoice = self.emit_invoice(date(2026, 1, 2))
        note = self.emit_credit(invoice, date(2026, 1, 5), "100")
        self.assertEqual(invoice.status, InvoiceStatus.ISSUED)
        self.assertEqual(note.total, Decimal("121.00"))
        entry = JournalEntry.objects.get(source_type=EntryOrigin.INVOICE, source_id=f"invoice:{invoice.pk}")
        self.assertEqual(entry.status, EntryStatus.POSTED)
        data = self.analytics(date(2026, 1, 7))
        self.assertEqual(data["monthly_billing"][-1]["adjusted_total"], "121.00")
        self.assertEqual(data["weekly_activity"][-2]["invoices_issued"], 1)
        self.assertEqual(data["weekly_activity"][-1]["credit_notes_issued"], 1)
        self.assertEqual(JournalEntry.objects.count(), 1)

    def test_multiple_credits_finish_invoice_across_months(self):
        """No duplica una factura acreditada por notas de meses diferentes. @version 1.0"""
        invoice = self.emit_invoice(date(2025, 12, 30))
        self.emit_credit(invoice, date(2026, 1, 2), "100")
        self.assertEqual(invoice.status, InvoiceStatus.ISSUED)
        self.emit_credit(invoice, date(2026, 1, 3), "100")
        self.assertEqual(invoice.status, InvoiceStatus.CANCELLED)
        data = self.analytics(date(2026, 1, 4))
        december, january = data["monthly_billing"][-2:]
        self.assertEqual((december["invoices_total"], december["adjusted_total"]), ("242.00", "242.00"))
        self.assertEqual((january["credit_notes_total"], january["adjusted_total"]), ("242.00", "-242.00"))
        self.assertEqual(data["weekly_activity"][-1]["invoices_issued"], 1)
        self.assertEqual(data["weekly_activity"][-1]["credit_notes_issued"], 2)
        self.assertEqual(JournalEntry.objects.count(), 1)
        self.assertEqual(JournalEntry.objects.get().status, EntryStatus.POSTED)

    def test_single_total_credit_preserves_original_invoice(self):
        """Una nota total conserva la factura en el mes original. @version 1.0"""
        invoice = self.emit_invoice(date(2025, 12, 30))
        self.emit_credit(invoice, date(2026, 1, 3), "200")
        self.assertEqual(invoice.status, InvoiceStatus.CANCELLED)
        data = self.analytics(date(2026, 1, 4))
        self.assertEqual(data["monthly_billing"][-2]["invoices_total"], "242.00")
        self.assertEqual(data["monthly_billing"][-1]["credit_notes_total"], "242.00")

    def test_cancelled_without_full_issued_credit_is_excluded(self):
        """No supone que toda cancelación con una nota parcial sea acreditación total. @version 1.0"""
        invoice = self.emit_invoice(date(2026, 1, 2))
        self.emit_credit(invoice, date(2026, 1, 3), "100")
        type(invoice).objects.filter(pk=invoice.pk).update(status=InvoiceStatus.CANCELLED)
        data = self.analytics(date(2026, 1, 4))
        self.assertEqual(data["monthly_billing"][-1]["invoices_total"], "0.00")
        self.assertEqual(data["weekly_activity"][-1]["invoices_issued"], 0)
