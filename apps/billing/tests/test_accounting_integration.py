from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.utils import timezone
from rest_framework import status

from apps.accounting.enums import AccountType, EntryOrigin, EntryStatus
from apps.accounting.models import Account, JournalEntry
from apps.accounting.services.journal_entry import create_invoice_journal_entry
from apps.billing.enums.invoice import CreditNoteType, InvoiceStatus
from apps.billing.enums.tax import TaxTreatment, VATCondition, VATRate
from apps.billing.models import (
    CreditNote, CreditNoteInvoice, CreditNoteItem, FiscalProfile, InvoiceItem, InvoiceSequence,
)
from apps.billing.services.numbering import assign_point_of_sale_number
from apps.billing.tests.test_invoice_issue import InvoiceFlowTestCase
from apps.company.models import Company, CompanyMember, CompanyRole


class InvoiceAccountingTests(InvoiceFlowTestCase):
    def test_mixed_tax_treatments_are_included_in_revenue(self):
        """Comprueba los totales y el asiento de una factura mixta. @version 1.0"""
        invoice = self.make_invoice()
        for treatment in (TaxTreatment.UNTAXED, TaxTreatment.EXEMPT):
            InvoiceItem.objects.create(
                invoice=invoice, description=treatment, quantity=1,
                unit_price=Decimal("50"), discount=0, tax_treatment=treatment,
            )
        response = self.client.post(self.issue_url(invoice))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        invoice.refresh_from_db()
        self.assertEqual((invoice.net_taxed, invoice.net_untaxed, invoice.net_exempt, invoice.vat_amount, invoice.total),
                         (Decimal("200"), Decimal("50"), Decimal("50"), Decimal("42"), Decimal("342")))
        entry = JournalEntry.objects.get(source_id=f"invoice:{invoice.pk}")
        self.assertEqual(entry.lines.get(account=self.fiscal_profile.revenue_account).credit, Decimal("300"))
        self.assertEqual(entry.lines.get(account=self.fiscal_profile.receivable_account).debit, Decimal("342"))
        self.assertEqual(entry.lines.get(account=self.fiscal_profile.vat_account).credit, Decimal("42"))

    def test_failure_preserves_existing_sequence_and_retry_creates_one_entry(self):
        """Verifica numeración y unicidad tras un error contable y reintento. @version 1.0"""
        first = self.make_invoice()
        self.assertEqual(self.client.post(self.issue_url(first)).status_code, status.HTTP_200_OK)
        invoice = self.make_invoice()
        with patch("apps.accounting.services.journal_entry.publish_journal_entry", side_effect=ValidationError("Fallo contable")):
            self.assertEqual(self.client.post(self.issue_url(invoice)).status_code, status.HTTP_400_BAD_REQUEST)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, InvoiceStatus.DRAFT)
        self.assertIsNone(invoice.number)
        self.assertEqual(InvoiceSequence.objects.get().last_number, 1)
        self.assertFalse(JournalEntry.objects.filter(source_id=f"invoice:{invoice.pk}").exists())
        self.assertEqual(self.client.post(self.issue_url(invoice)).status_code, status.HTTP_200_OK)
        invoice.refresh_from_db()
        self.assertEqual(invoice.number, 2)
        self.assertEqual(self.client.post(self.issue_url(invoice)).status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(JournalEntry.objects.filter(source_id=f"invoice:{invoice.pk}").count(), 1)

    def test_positive_invoice_without_any_account_is_rejected(self):
        """Una factura positiva sin configuración no deja datos parciales. @version 1.0"""
        self.fiscal_profile.receivable_account = None
        self.fiscal_profile.revenue_account = None
        self.fiscal_profile.vat_account = None
        self.fiscal_profile.save()
        invoice = self.make_invoice()
        response = self.client.post(self.issue_url(invoice))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("receivable_account", response.data)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, InvoiceStatus.DRAFT)
        self.assertIsNone(invoice.number)
        self.assertFalse(InvoiceSequence.objects.exists())
        self.assertFalse(JournalEntry.objects.exists())

    def test_existing_source_rejects_emission_and_rolls_back(self):
        invoice = self.make_invoice()
        JournalEntry.objects.create(
            company=self.company, accounting_date=timezone.localdate(),
            description="Origen existente", source_type=EntryOrigin.INVOICE,
            source_id=f"invoice:{invoice.pk}",
        )
        response = self.client.post(self.issue_url(invoice))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("accounting", response.data)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, InvoiceStatus.DRAFT)
        self.assertIsNone(invoice.number)
        self.assertFalse(invoice.taxes.exists())
        self.assertFalse(InvoiceSequence.objects.exists())
        self.assertEqual(JournalEntry.objects.count(), 1)

    def test_accounting_publication_rejects_unbalanced_amounts(self):
        with self.assertRaises(ValidationError):
            create_invoice_journal_entry(
                company=self.company, fiscal_profile=self.fiscal_profile,
                invoice_id=123, accounting_date=timezone.localdate(),
                description="Factura", total=Decimal("121"),
                net=Decimal("99"), vat=Decimal("21"),
            )
        self.assertFalse(JournalEntry.objects.exists())

    def test_invoice_with_vat_is_published_and_visible_in_reports(self):
        invoice = self.make_invoice()
        response = self.client.post(self.issue_url(invoice))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        entry = JournalEntry.objects.get(company=self.company, source_type=EntryOrigin.INVOICE, source_id=f"invoice:{invoice.pk}")
        self.assertEqual(entry.status, EntryStatus.POSTED)
        self.assertEqual(entry.currency, "ARS")
        invoice.refresh_from_db()
        self.assertEqual(entry.accounting_date, invoice.issue_date)
        lines = {line.account_id: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(lines, {
            self.fiscal_profile.receivable_account_id: (Decimal("242"), Decimal("0")),
            self.fiscal_profile.revenue_account_id: (Decimal("0"), Decimal("200")),
            self.fiscal_profile.vat_account_id: (Decimal("0"), Decimal("42")),
        })
        self.assertEqual(sum(debit for debit, _ in lines.values()), sum(credit for _, credit in lines.values()))

        base = f"/api/accounting/companies/{self.company.pk}/"
        history = self.client.get(base + "journal-entries/")
        diary = self.client.get(base + "reports/daily-journal/")
        ledger = self.client.get(base + f"reports/general-ledger/{self.fiscal_profile.receivable_account_id}/")
        trial = self.client.get(base + "reports/trial-balance/")
        for result in (history, diary, ledger, trial):
            self.assertEqual(result.status_code, status.HTTP_200_OK)
        self.assertEqual(history.data[0]["source_id"], f"invoice:{invoice.pk}")
        self.assertEqual(history.data[0]["source_type"], EntryOrigin.INVOICE)
        self.assertEqual(history.data[0]["status"], EntryStatus.POSTED)
        self.assertEqual(diary.data[0]["id"], entry.pk)
        expected = {
            self.fiscal_profile.receivable_account_id: (invoice.total, Decimal("0")),
            self.fiscal_profile.revenue_account_id: (Decimal("0"), invoice.net_taxed),
            self.fiscal_profile.vat_account_id: (Decimal("0"), invoice.vat_amount),
        }
        diary_lines = {
            line["account"]: (Decimal(line["debit"]), Decimal(line["credit"]))
            for line in diary.data[0]["lines"]
        }
        self.assertEqual(diary_lines, expected)
        self.assertEqual(diary.data[0]["source_id"], f"invoice:{invoice.pk}")
        self.assertEqual(len(ledger.data), 1)
        self.assertEqual(ledger.data[0]["entry_number"], entry.number)
        self.assertEqual(Decimal(ledger.data[0]["debit"]), invoice.total)
        self.assertEqual(Decimal(ledger.data[0]["credit"]), Decimal("0"))
        self.assertEqual(Decimal(ledger.data[0]["balance"]), invoice.total)
        rows = {row["account"]: row for row in trial.data}
        self.assertEqual(set(rows), set(expected))
        for account_id, (debit, credit) in expected.items():
            self.assertEqual(Decimal(rows[account_id]["total_debit"]), debit)
            self.assertEqual(Decimal(rows[account_id]["total_credit"]), credit)
            self.assertEqual(Decimal(rows[account_id]["balance"]), debit - credit)

        self.assertEqual(self.client.post(self.issue_url(invoice)).status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(JournalEntry.objects.count(), 1)

    def test_without_vat_does_not_require_vat_account(self):
        self.fiscal_profile.vat_account = None
        self.fiscal_profile.save(update_fields=["vat_account"])
        invoice = self.make_invoice()
        invoice.items.update(tax_treatment=TaxTreatment.EXEMPT, vat_rate=None)
        self.assertEqual(self.client.post(self.issue_url(invoice)).status_code, status.HTTP_200_OK)
        entry = JournalEntry.objects.get()
        self.assertEqual(entry.lines.count(), 2)
        self.assertEqual(entry.lines.get(account=self.fiscal_profile.revenue_account).credit, Decimal("200"))
        self.assertEqual(entry.lines.get(account=self.fiscal_profile.receivable_account).debit, Decimal("200"))
        self.assertEqual(entry.status, EntryStatus.POSTED)

    def test_zero_invoice_needs_no_accounts_or_entry(self):
        self.fiscal_profile.receivable_account = None
        self.fiscal_profile.revenue_account = None
        self.fiscal_profile.vat_account = None
        self.fiscal_profile.save()
        invoice = self.make_invoice()
        invoice.items.update(unit_price=0)
        self.assertEqual(self.client.post(self.issue_url(invoice)).status_code, status.HTTP_200_OK)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, InvoiceStatus.ISSUED)
        self.assertFalse(JournalEntry.objects.exists())

    def test_required_accounts_and_inactive_account_reject_emission(self):
        for field in ("receivable_account", "revenue_account", "vat_account"):
            with self.subTest(field=field):
                invoice = self.make_invoice()
                account = getattr(self.fiscal_profile, field)
                setattr(self.fiscal_profile, field, None)
                self.fiscal_profile.save(update_fields=[field])
                response = self.client.post(self.issue_url(invoice))
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn(field, response.data)
                invoice.refresh_from_db()
                self.assertEqual(invoice.status, InvoiceStatus.DRAFT)
                self.assertIsNone(invoice.number)
                self.assertFalse(invoice.taxes.exists())
                self.assertFalse(InvoiceSequence.objects.exists())
                self.assertFalse(JournalEntry.objects.exists())
                setattr(self.fiscal_profile, field, account)
                self.fiscal_profile.save(update_fields=[field])
        account.is_active = False
        account.save(update_fields=["is_active"])
        response = self.client.post(self.issue_url(self.make_invoice()))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("vat_account", response.data)

    def test_publication_failure_rolls_back_all_changes(self):
        invoice = self.make_invoice()
        with patch("apps.accounting.services.journal_entry.publish_journal_entry", side_effect=ValidationError("Fallo contable")):
            response = self.client.post(self.issue_url(invoice))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, InvoiceStatus.DRAFT)
        self.assertIsNone(invoice.number)
        self.assertIsNone(invoice.issue_date)
        self.assertIsNone(invoice.issuer_legal_name)
        self.assertEqual(invoice.total, Decimal("0"))
        self.assertEqual(invoice.vat_amount, Decimal("0"))
        self.assertFalse(invoice.taxes.exists())
        self.assertFalse(InvoiceSequence.objects.exists())
        self.assertFalse(JournalEntry.objects.exists())
        self.assertEqual(self.client.post(self.issue_url(invoice)).status_code, status.HTTP_200_OK)

    def test_profile_accepts_only_active_accounts_of_company_and_type(self):
        url = f"/api/billing/companies/{self.company.pk}/fiscal-profile/"
        other = Company.objects.create(name="Otra")
        foreign = Account.objects.create(company=other, code="1", name="Otra", account_type=AccountType.ASSET)
        inactive = Account.objects.create(company=self.company, code="4", name="Inactiva", account_type=AccountType.ASSET, is_active=False)
        for account in (foreign, inactive, self.fiscal_profile.revenue_account):
            with self.subTest(account=account.pk):
                response = self.client.patch(url, {"receivable_account": account.pk}, format="json")
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        response = self.client.patch(url, {"receivable_account": self.fiscal_profile.receivable_account_id}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_profile_validates_each_account_role(self):
        url = f"/api/billing/companies/{self.company.pk}/fiscal-profile/"
        other = Company.objects.create(name="Otra")
        for index, (field, kind, wrong_account) in enumerate((
            ("receivable_account", AccountType.ASSET, self.fiscal_profile.vat_account),
            ("revenue_account", AccountType.REVENUE, self.fiscal_profile.receivable_account),
            ("vat_account", AccountType.LIABILITY, self.fiscal_profile.revenue_account),
        )):
            inactive = Account.objects.create(
                company=self.company, code=f"inactive-{index}", name="Inactiva",
                account_type=kind, is_active=False,
            )
            foreign = Account.objects.create(
                company=other, code=str(index), name="Ajena", account_type=kind,
            )
            for account in (inactive, foreign, wrong_account):
                with self.subTest(field=field, account=account.pk):
                    response = self.client.patch(url, {field: account.pk}, format="json")
                    self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                    self.assertIn(field, response.data)

    def test_foreign_account_in_persisted_profile_is_rejected(self):
        other = Company.objects.create(name="Otra")
        account = Account.objects.create(company=other, code="1", name="Otra", account_type=AccountType.ASSET)
        self.fiscal_profile.receivable_account = account
        self.fiscal_profile.save(update_fields=["receivable_account"])
        response = self.client.post(self.issue_url(self.make_invoice()))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("receivable_account", response.data)
        self.assertFalse(JournalEntry.objects.exists())

    def test_configure_and_read_all_accounts_through_profile_api(self):
        url = f"/api/billing/companies/{self.company.pk}/fiscal-profile/"
        accounts = {
            "receivable_account": self.fiscal_profile.receivable_account_id,
            "revenue_account": self.fiscal_profile.revenue_account_id,
            "vat_account": self.fiscal_profile.vat_account_id,
        }
        self.fiscal_profile.receivable_account = None
        self.fiscal_profile.revenue_account = None
        self.fiscal_profile.vat_account = None
        self.fiscal_profile.save()
        response = self.client.patch(url, accounts, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual({key: response.data[key] for key in accounts}, accounts)
        invoice = self.make_invoice()
        self.assertEqual(self.client.post(self.issue_url(invoice)).status_code, status.HTTP_200_OK)
        self.assertEqual(set(JournalEntry.objects.get().lines.values_list("account_id", flat=True)), set(accounts.values()))

    def test_invoice_draft_and_edits_do_not_create_entries(self):
        invoice = self.make_invoice()
        response = self.client.patch(
            f"{self.base_url}{invoice.pk}/", {"receiver_name": "Otro nombre"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        item = invoice.items.get()
        response = self.client.patch(
            f"{self.base_url}{invoice.pk}/items/{item.pk}/", {"unit_price": "50.00"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(JournalEntry.objects.exists())

    def test_company_reports_and_invoice_entries_are_isolated(self):
        other = Company.objects.create(
            name="Otra", legal_name="Otra SA", tax_id="30000000007",
            address_street="Calle", address_city="Ciudad",
        )
        CompanyMember.objects.create(
            user=self.user, company=other, role=CompanyRole.objects.get(code="owner")
        )
        accounts = [
            Account.objects.create(company=other, code=str(i), name=name, account_type=kind)
            for i, name, kind in (
                (1, "Clientes", AccountType.ASSET),
                (2, "Ventas", AccountType.REVENUE),
                (3, "IVA", AccountType.LIABILITY),
            )
        ]
        profile = FiscalProfile.objects.create(
            company=other, vat_condition=VATCondition.REGISTERED_RESPONSIBLE,
            receivable_account=accounts[0], revenue_account=accounts[1], vat_account=accounts[2],
        )
        own_invoice = self.make_invoice()
        foreign_invoice = self.make_invoice(point_of_sale=assign_point_of_sale_number(profile))
        self.assertEqual(self.client.post(self.issue_url(own_invoice)).status_code, status.HTTP_200_OK)
        other_url = f"/api/billing/companies/{other.pk}/invoices/{foreign_invoice.pk}/issue/"
        self.assertEqual(self.client.post(other_url).status_code, status.HTTP_200_OK)
        for company, invoice, expected_accounts, foreign_account in (
            (self.company, own_invoice, {self.fiscal_profile.receivable_account_id, self.fiscal_profile.revenue_account_id, self.fiscal_profile.vat_account_id}, accounts[0]),
            (other, foreign_invoice, {account.pk for account in accounts}, self.fiscal_profile.receivable_account),
        ):
            base = f"/api/accounting/companies/{company.pk}/"
            history = self.client.get(base + "journal-entries/")
            diary = self.client.get(base + "reports/daily-journal/")
            trial = self.client.get(base + "reports/trial-balance/")
            for response in (history, diary, trial):
                self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual([row["source_id"] for row in history.data], [f"invoice:{invoice.pk}"])
            self.assertEqual({line["account"] for line in diary.data[0]["lines"]}, expected_accounts)
            self.assertEqual({row["account"] for row in trial.data}, expected_accounts)
            self.assertEqual(self.client.get(base + f"reports/general-ledger/{foreign_account.pk}/").status_code, status.HTTP_404_NOT_FOUND)

    def test_credit_note_does_not_change_invoice_entry(self):
        invoice = self.make_invoice()
        self.assertEqual(self.client.post(self.issue_url(invoice)).status_code, status.HTTP_200_OK)
        entry = JournalEntry.objects.get()
        original = list(entry.lines.values_list("account_id", "debit", "credit"))
        note = CreditNote.objects.create(point_of_sale=self.point_of_sale, credit_note_type=CreditNoteType.CREDIT_NOTE_B)
        association = CreditNoteInvoice.objects.create(credit_note=note, invoice=invoice)
        CreditNoteItem.objects.create(
            credit_note_invoice=association, description="Devolución", quantity=1,
            unit_price=100, tax_treatment=TaxTreatment.TAXED, vat_rate=VATRate.TWENTY_ONE,
        )
        url = f"/api/billing/companies/{self.company.pk}/credit-notes/{note.pk}/issue/"
        self.assertEqual(self.client.post(url).status_code, status.HTTP_200_OK)
        note.refresh_from_db()
        self.assertEqual(note.status, InvoiceStatus.ISSUED)
        self.assertEqual(note.total, Decimal("121"))
        entry.refresh_from_db()
        self.assertEqual(entry.status, EntryStatus.POSTED)
        self.assertEqual(list(entry.lines.values_list("account_id", "debit", "credit")), original)
        self.assertEqual(JournalEntry.objects.count(), 1)

    def test_manual_entry_can_be_created_and_published_after_invoice(self):
        invoice = self.make_invoice()
        self.assertEqual(self.client.post(self.issue_url(invoice)).status_code, status.HTTP_200_OK)
        url = f"/api/accounting/companies/{self.company.pk}/journal-entries/"
        payload = {
            "accounting_date": str(timezone.localdate()), "description": "Manual",
            "lines": [
                {"account": self.fiscal_profile.receivable_account_id, "description": "Debe", "debit": "10.00", "credit": "0.00"},
                {"account": self.fiscal_profile.revenue_account_id, "description": "Haber", "debit": "0.00", "credit": "10.00"},
            ],
        }
        response = self.client.post(url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["status"], EntryStatus.DRAFT)
        self.assertEqual(response.data["source_type"], EntryOrigin.MANUAL)
        entry_id = response.data["id"]
        response = self.client.post(f"{url}{entry_id}/publish/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], EntryStatus.POSTED)
        history = self.client.get(url)
        self.assertEqual({row["source_type"] for row in history.data}, {EntryOrigin.MANUAL, EntryOrigin.INVOICE})
