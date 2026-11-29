from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.accounting.models import JournalEntry
from apps.billing.enums.invoice import CreditNoteType, InvoiceStatus
from apps.billing.enums.tax import TaxTreatment, VATRate
from apps.billing.models import CreditNote, CreditNoteInvoice, CreditNoteItem
from apps.billing.services.representation import render_pdf
from apps.billing.tests.test_credit_note import CreditNoteAPITestCase, create_invoice
from apps.billing.tests.test_invoice_issue import InvoiceFlowTestCase
from apps.billing.tests.test_exchange_rates import provider_response


class ForeignInvoiceTests(InvoiceFlowTestCase):
    def payload(self, **extra):
        """Prepara datos para crear una factura mediante la API. @version 1.0"""
        data = dict(point_of_sale=self.point_of_sale.pk, invoice_type=6, concept=1,
                    receiver_name="Cliente", receiver_vat_condition=5,
                    receiver_document_type=96, receiver_document_number="12345678",
                    receiver_address="Dirección")
        data.update(extra)
        return data

    def quote(self, currency="USD", rate="1500.123456789012", source="MANUAL"):
        """Devuelve la cotización enviada por el cliente. @version 1.0"""
        return dict(currency=currency, exchange_rate=rate,
                    exchange_rate_date="2025-01-03", exchange_rate_source=source)

    def test_creation_and_validation(self):
        response = self.client.post(self.base_url, self.payload(), format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["currency"], "ARS")
        self.assertEqual(Decimal(response.data["exchange_rate"]), Decimal("1"))
        for currency in ("USD", "EUR", "BRL"):
            response = self.client.post(self.base_url, self.payload(**self.quote(currency)), format="json")
            self.assertEqual(response.status_code, 201, response.data)
            self.assertEqual(response.data["currency"], currency)
            self.assertEqual(response.data["exchange_rate"], "1500.123456789012")
        cases = [
            {"currency": "ABC"}, {"currency": "USD"},
            self.quote(rate="0"), self.quote(rate="-1"), self.quote(rate="NaN"),
            self.quote(rate="Infinity"), self.quote(rate="abc"),
            self.quote(rate="1.1234567890123"),
            {**self.quote(), "exchange_rate_date": "2025-02-30"},
            {**self.quote(), "exchange_rate_source": "INTERNAL"},
            {"currency": "ARS", "exchange_rate": "2"},
        ]
        for values in cases:
            with self.subTest(values=values):
                self.assertEqual(self.client.post(self.base_url, self.payload(**values), format="json").status_code, 400)

    def test_changing_draft_currency_requires_new_quote(self):
        invoice = self.make_invoice()
        url = f"{self.base_url}{invoice.pk}/"
        self.assertEqual(self.client.patch(url, {"currency": "USD"}, format="json").status_code, 400)
        self.assertEqual(self.client.patch(url, self.quote(), format="json").status_code, 200)
        self.assertEqual(self.client.patch(url, {"currency": "EUR"}, format="json").status_code, 400)
        response = self.client.patch(url, {"currency": "ARS"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Decimal(response.data["exchange_rate"]), 1)
        self.assertIsNone(response.data["exchange_rate_date"])
        self.assertEqual(invoice.items.get().unit_price, Decimal("100"))

    @patch("apps.billing.services.exchange_rates.httpx.get")
    def test_reference_quote_can_be_saved_and_issued_offline(self, get):
        from django.core.cache import cache

        cache.clear()
        self.addCleanup(cache.clear)
        get.return_value = provider_response()
        quote = self.client.get("/api/billing/exchange-rates/", {"currency": "USD"}).data
        invoice = self.make_invoice()
        payload = {"currency": quote["currency"], "exchange_rate": quote["rate"],
                   "exchange_rate_date": quote["date"], "exchange_rate_source": quote["source"]}
        response = self.client.patch(f"{self.base_url}{invoice.pk}/", payload, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        get.side_effect = AssertionError("La emisión no debe consultar al proveedor")
        self.assertEqual(self.client.post(self.issue_url(invoice)).status_code, 200)
        get.assert_called_once()

    def test_foreign_discount_and_exempt_invoice(self):
        invoice = self.make_invoice(currency="BRL", exchange_rate=Decimal("2.5"),
                                    exchange_rate_date=date(2025, 1, 3), exchange_rate_source="MANUAL")
        invoice.items.update(discount=Decimal("10"), tax_treatment=TaxTreatment.EXEMPT, vat_rate=None)
        response = self.client.post(self.issue_url(invoice))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["total"], "180.00")
        entry = JournalEntry.objects.get(source_id=f"invoice:{invoice.pk}")
        self.assertEqual(entry.lines.count(), 2)
        self.assertEqual(entry.lines.get(account=self.fiscal_profile.receivable_account).debit, Decimal("450"))
        self.assertEqual(entry.lines.get(account=self.fiscal_profile.revenue_account).credit, Decimal("450"))

    @patch("apps.billing.services.exchange_rates.httpx.get", side_effect=AssertionError("unexpected HTTP"))
    def test_issue_and_reports_use_historical_rates(self, get):
        for currency, rate, source in (("USD", "1500", "MANUAL"), ("EUR", "1800", "FRANKFURTER"), ("BRL", "300", "MANUAL")):
            invoice = self.make_invoice(currency=currency, exchange_rate=Decimal(rate),
                                        exchange_rate_date=date(2025, 1, 3), exchange_rate_source=source)
            self.assertFalse(JournalEntry.objects.filter(source_id=f"invoice:{invoice.pk}").exists())
            response = self.client.post(self.issue_url(invoice))
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data["total"], "242.00")
            entry = JournalEntry.objects.get(source_id=f"invoice:{invoice.pk}")
            self.assertEqual(entry.currency, "ARS")
            self.assertEqual(entry.status, "POSTED")
            self.assertEqual(entry.lines.get(account=self.fiscal_profile.receivable_account).debit, Decimal("242") * Decimal(rate))
            self.assertEqual(entry.lines.get(account=self.fiscal_profile.revenue_account).credit, Decimal("200") * Decimal(rate))
            self.assertEqual(entry.lines.get(account=self.fiscal_profile.vat_account).credit, Decimal("42") * Decimal(rate))
            self.assertEqual(self.client.patch(f"{self.base_url}{invoice.pk}/", {"exchange_rate": "1"}, format="json").status_code, 400)
        base = f"/api/accounting/companies/{self.company.pk}/"
        history = self.client.get(base + "journal-entries/")
        diary = self.client.get(base + "reports/daily-journal/")
        ledger = self.client.get(base + f"reports/general-ledger/{self.fiscal_profile.receivable_account_id}/")
        trial = self.client.get(base + "reports/trial-balance/")
        self.assertEqual(len(history.data), 3)
        self.assertEqual(len(diary.data), 3)
        self.assertTrue(all(row["currency"] == "ARS" and row["status"] == "POSTED" for row in history.data))
        self.assertEqual(sum(Decimal(line["debit"]) for row in diary.data for line in row["lines"]), Decimal("871200"))
        self.assertEqual(sum(Decimal(line["credit"]) for row in diary.data for line in row["lines"]), Decimal("871200"))
        self.assertEqual(sum(Decimal(row["debit"]) for row in ledger.data), Decimal("871200"))
        row = next(row for row in trial.data if row["account"] == self.fiscal_profile.receivable_account_id)
        self.assertEqual(Decimal(row["total_debit"]), Decimal("871200"))
        get.assert_not_called()

    def test_rounding_zero_and_rollback(self):
        invoice = self.make_invoice(currency="USD", exchange_rate=Decimal("1.025"),
                                    exchange_rate_date=date(2025, 1, 3), exchange_rate_source="MANUAL")
        invoice.items.update(quantity=1, unit_price=Decimal("0.03"))
        response = self.client.post(self.issue_url(invoice))
        self.assertEqual(response.status_code, 200, response.data)
        entry = JournalEntry.objects.get(source_id=f"invoice:{invoice.pk}")
        self.assertEqual(entry.lines.get(account=self.fiscal_profile.receivable_account).debit, Decimal("0.04"))
        self.assertEqual(entry.lines.get(account=self.fiscal_profile.vat_account).credit, Decimal("0.01"))
        self.assertEqual(entry.lines.get(account=self.fiscal_profile.revenue_account).credit, Decimal("0.03"))

        tiny = self.make_invoice(currency="USD", exchange_rate=Decimal("0.001"),
                                 exchange_rate_date=date(2025, 1, 3), exchange_rate_source="MANUAL")
        tiny.items.update(quantity=1, unit_price=Decimal("0.01"), tax_treatment=TaxTreatment.EXEMPT, vat_rate=None)
        result = self.client.post(self.issue_url(tiny))
        self.assertEqual(result.status_code, 400)
        tiny.refresh_from_db()
        self.assertEqual(tiny.status, InvoiceStatus.DRAFT)
        self.assertIsNone(tiny.number)
        self.assertFalse(JournalEntry.objects.filter(source_id=f"invoice:{tiny.pk}").exists())

        zero = self.make_invoice(currency="EUR", exchange_rate=Decimal("1500"),
                                 exchange_rate_date=date(2025, 1, 3), exchange_rate_source="MANUAL")
        zero.items.update(unit_price=0)
        self.assertEqual(self.client.post(self.issue_url(zero)).status_code, 200)
        self.assertFalse(JournalEntry.objects.filter(source_id=f"invoice:{zero.pk}").exists())

    def test_missing_rate_metadata_and_overflow_reject_emission(self):
        missing = self.make_invoice(currency="USD")
        response = self.client.post(self.issue_url(missing))
        self.assertEqual(response.status_code, 400)
        self.assertIn("exchange_rate", response.data)
        large = self.make_invoice(currency="USD", exchange_rate=Decimal("999999999999"),
                                  exchange_rate_date=date(2025, 1, 3), exchange_rate_source="MANUAL")
        large.items.update(unit_price=Decimal("99999999"))
        response = self.client.post(self.issue_url(large))
        self.assertEqual(response.status_code, 400)
        large.refresh_from_db()
        self.assertEqual(large.status, InvoiceStatus.DRAFT)
        self.assertFalse(JournalEntry.objects.exists())

    def test_pdf_contains_currency(self):
        invoice = self.make_invoice(currency="USD", exchange_rate=Decimal("1500"), exchange_rate_date=date(2025, 1, 3), exchange_rate_source="MANUAL")
        self.assertEqual(self.client.post(self.issue_url(invoice)).status_code, 200)
        invoice.refresh_from_db()
        with patch("apps.billing.services.representation.Paragraph", wraps=__import__("reportlab.platypus", fromlist=["Paragraph"]).Paragraph) as paragraph:
            self.assertTrue(render_pdf(invoice).startswith(b"%PDF"))
        self.assertTrue(any("Moneda: USD" in str(call.args[0]) for call in paragraph.call_args_list))


class ForeignCreditNoteTests(CreditNoteAPITestCase):
    def test_association_rejects_mixed_currencies_and_rates(self):
        first = create_invoice(self.point_of_sale, currency="USD", exchange_rate=Decimal("1500"), exchange_rate_date=date(2025, 1, 3), exchange_rate_source="MANUAL")
        other_currency = create_invoice(self.point_of_sale, currency="EUR", exchange_rate=Decimal("1500"), exchange_rate_date=date(2025, 1, 3), exchange_rate_source="MANUAL")
        other_rate = create_invoice(self.point_of_sale, currency="USD", exchange_rate=Decimal("1600"), exchange_rate_date=date(2025, 1, 3), exchange_rate_source="MANUAL")
        self.assertEqual(self.associate(first).status_code, 201)
        self.credit_note.refresh_from_db()
        self.assertEqual(self.credit_note.currency, "USD")
        self.assertEqual(self.credit_note.exchange_rate, Decimal("1500"))
        self.assertEqual(self.associate(other_currency).status_code, 400)
        self.assertEqual(self.associate(other_rate).status_code, 400)


class ForeignCreditNoteIssueTests(InvoiceFlowTestCase):
    def test_foreign_credit_note_copies_historical_rate_without_entry(self):
        note = CreditNote.objects.create(point_of_sale=self.point_of_sale, credit_note_type=CreditNoteType.CREDIT_NOTE_B)
        invoice = self.make_invoice(total=Decimal("242"), status=InvoiceStatus.ISSUED, currency="USD", exchange_rate=Decimal("1500"), exchange_rate_date=date(2025, 1, 3), exchange_rate_source="FRANKFURTER")
        association = CreditNoteInvoice.objects.create(credit_note=note, invoice=invoice)
        CreditNoteItem.objects.create(credit_note_invoice=association, description="Producto", quantity=1, unit_price=100, tax_treatment=TaxTreatment.TAXED, vat_rate=VATRate.TWENTY_ONE)
        response = self.client.post(f"/api/billing/companies/{self.company.pk}/credit-notes/{note.pk}/issue/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["currency"], "USD")
        self.assertEqual(response.data["exchange_rate_source"], "FRANKFURTER")
        self.assertEqual(response.data["exchange_rate_date"], "2025-01-03")
        self.assertEqual(response.data["total"], "121.00")
        self.assertFalse(JournalEntry.objects.exists())


class CurrencyMigrationTests(TransactionTestCase):
    def test_existing_documents_are_preserved_as_ars(self):
        executor = MigrationExecutor(connection)
        old = [("billing", "0007_fiscalprofile_accounting_accounts")]
        new = [("billing", "0008_document_currency")]
        executor.migrate(old)
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(new))
        apps = executor.loader.project_state(old).apps
        company = apps.get_model("companies", "Company").objects.create(name="Histórica")
        profile = apps.get_model("billing", "FiscalProfile").objects.create(company_id=company.pk, vat_condition=1)
        point = apps.get_model("billing", "PointOfSale").objects.create(fiscal_profile_id=profile.pk, number=1)
        invoice = apps.get_model("billing", "Invoice").objects.create(point_of_sale_id=point.pk, invoice_type=6, concept=1, receiver_name="Cliente", receiver_vat_condition=5, receiver_document_type=96, receiver_document_number="12345678", receiver_address="Calle", total=Decimal("123.45"), status="issued")
        note = apps.get_model("billing", "CreditNote").objects.create(point_of_sale_id=point.pk, credit_note_type=8, total=Decimal("12.34"), status="issued")
        executor = MigrationExecutor(connection)
        executor.migrate(new)
        apps = executor.loader.project_state(new).apps
        for model, pk, total in (("Invoice", invoice.pk, Decimal("123.45")), ("CreditNote", note.pk, Decimal("12.34"))):
            document = apps.get_model("billing", model).objects.get(pk=pk)
            self.assertEqual((document.currency, document.exchange_rate, document.exchange_rate_source, document.exchange_rate_date, document.total), ("ARS", Decimal("1"), "INTERNAL", None, total))
