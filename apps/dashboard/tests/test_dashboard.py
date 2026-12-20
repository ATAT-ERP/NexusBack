import uuid
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient, APITestCase

from apps.accounting.enums import EntryStatus
from apps.accounting.models import JournalEntry
from apps.billing.enums import VATCondition
from apps.billing.enums.invoice import InvoiceStatus
from apps.billing.models import CreditNote, FiscalProfile, Invoice
from apps.billing.services.numbering import assign_point_of_sale_number
from apps.cloud.models import File
from apps.company.models import Company, CompanyMember, CompanyRole
from apps.deadlines.models import Deadline
from apps.users.models import User


@patch("apps.dashboard.queries.business_date", return_value=date(2026, 1, 1))
class DashboardTests(APITestCase):
    """Comprueba alcance, agregaciones y consultas del dashboard. @version 1.0"""

    def setUp(self):
        """Prepara dos empresas autorizadas y una ajena. @version 1.0"""
        self.user = User.objects.create(id=uuid.uuid4())
        self.other_user = User.objects.create(id=uuid.uuid4())
        self.role = CompanyRole.objects.get(code="member")
        self.company = self.add_company("Una")
        self.second = self.add_company("Dos")
        self.foreign = Company.objects.create(name="Ajena")
        self.inactive = self.add_company("Inactiva", is_active=False)
        self.profile = FiscalProfile.objects.create(company=self.company, vat_condition=VATCondition.MONOTAX)
        self.point = assign_point_of_sale_number(self.profile)
        self.client.force_authenticate(self.user)

    def add_company(self, name, **kwargs):
        """Agrega una membresía para el usuario de prueba. @version 1.0"""
        company = Company.objects.create(name=name, **kwargs)
        CompanyMember.objects.create(user=self.user, company=company, role=self.role)
        return company

    def deadline(self, due, company=None, owner=None, status="pending"):
        """Crea un vencimiento para verificar su privacidad y fechas. @version 1.0"""
        return Deadline.objects.create(company=company or self.company, owner=owner or self.user,
                                       name="Tarea", due_date=due, status=status)

    def invoice(self, **kwargs):
        """Crea una factura con campos fiscales mínimos. @version 1.0"""
        values = dict(point_of_sale=self.point, invoice_type=6, concept=1, receiver_name="Cliente",
                      receiver_vat_condition=5, receiver_document_type=96,
                      receiver_document_number="12345678", receiver_address="Calle")
        values.update(kwargs)
        return Invoice.objects.create(**values)

    def credit(self, **kwargs):
        """Crea una nota con los importes indicados. @version 1.0"""
        return CreditNote.objects.create(point_of_sale=self.point, credit_note_type=8, **kwargs)

    def test_auth_and_scope(self, _clock):
        """Restringe acceso, valida UUID y admite alcance empresarial inactivo. @version 1.0"""
        self.assertIn(APIClient().get("/api/dashboard/summary/").status_code, (401, 403))
        for endpoint in ("summary", "analytics"):
            url = f"/api/dashboard/{endpoint}/"
            self.assertEqual(self.client.get(url, {"company_id": "bad"}).status_code, 400)
            for pk in (self.foreign.id, uuid.uuid4()):
                self.assertEqual(self.client.get(url, {"company_id": pk}).status_code, 404)
            self.assertEqual(self.client.get(url, {"company_id": self.inactive.id}).status_code, 200)
        result = self.client.get("/api/dashboard/summary/").data
        self.assertEqual(result["totals"]["active_companies"], 2)
        self.assertEqual({row["id"] for row in result["companies"]}, {self.company.id, self.second.id})

    def test_summary_counts_privacy_and_configuration(self, _clock):
        """Separa borradores y omite vencimientos ajenos e inactivos. @version 1.0"""
        self.deadline(date(2025, 12, 31))
        self.deadline(date(2026, 1, 8))
        self.deadline(date(2026, 1, 9))
        self.deadline(date(2026, 1, 1), owner=self.other_user)
        self.deadline(date(2025, 12, 1), company=self.inactive)
        self.invoice()
        self.invoice(status=InvoiceStatus.ISSUED)
        self.credit()
        JournalEntry.objects.create(company=self.company, accounting_date=date(2026, 1, 1), description="A")
        result = self.client.get("/api/dashboard/summary/").data
        self.assertEqual(result["totals"]["pending"], 3)
        self.assertEqual(result["totals"]["overdue"], 1)
        self.assertEqual(result["totals"]["upcoming"], 1)
        self.assertIsNone(result["totals"]["documents_draft"])
        self.assertEqual(result["billing_coverage"], {"companies_considered": 2, "companies_available": 1, "status": "partial"})
        self.assertEqual(result["billing_subtotal"], {"invoices_draft": 1, "credit_notes_draft": 1, "documents_draft": 2})
        row = next(row for row in result["companies"] if row["id"] == self.company.id)
        self.assertEqual((row["invoices_draft"], row["credit_notes_draft"], row["documents_draft"]), (1, 1, 2))
        self.assertEqual(row["journal_entries_draft"], 1)
        self.assertFalse(next(row for row in result["companies"] if row["id"] == self.second.id)["billing_available"])
        scoped = self.client.get("/api/dashboard/summary/", {"company_id": self.company.id}).data
        self.assertEqual(scoped["totals"]["documents_draft"], 2)
        self.assertEqual(scoped["billing_coverage"]["status"], "complete")

    def test_recent_limits_and_order(self, _clock):
        """Limita resultados recientes y sólo incluye empresas autorizadas. @version 1.0"""
        for offset in range(7):
            self.deadline(date(2026, 1, 1) + timedelta(days=offset))
            File.objects.create(company=self.company, name=str(offset), original_name="a.pdf",
                                storage_key=str(offset), mime_type="application/pdf", size=1)
        File.objects.create(company=self.foreign, name="Ajeno", original_name="b.pdf",
                            storage_key="foreign", mime_type="application/pdf", size=1)
        result = self.client.get("/api/dashboard/summary/").data
        self.assertEqual(len(result["upcoming_deadlines"]), 5)
        self.assertEqual([row["due_date"] for row in result["upcoming_deadlines"]],
                         [date(2026, 1, 1) + timedelta(days=i) for i in range(5)])
        self.assertEqual([row["name"] for row in result["recent_documents"]], ["6", "5", "4", "3", "2"])

    def test_analytics_weeks_months_and_decimal(self, _clock):
        """Agrupa estados y fechas, con moneda y períodos vacíos. @version 1.0"""
        self.invoice(status=InvoiceStatus.ISSUED, issue_date=date(2025, 12, 30), total=Decimal("100.01"), currency="USD")
        self.invoice(status=InvoiceStatus.CANCELLED, issue_date=date(2025, 12, 30), total=Decimal("999.00"), currency="USD")
        self.credit(status=InvoiceStatus.ISSUED, issue_date=date(2026, 1, 1), total=Decimal("120.02"), currency="USD")
        self.deadline(date(2026, 1, 1))
        self.deadline(date(2026, 1, 8))
        self.deadline(date(2026, 1, 9))
        self.deadline(date(2026, 1, 2), status="completed")
        result = self.client.get("/api/dashboard/analytics/", {"company_id": self.company.id}).data
        self.assertEqual(result["weekly_activity"][-1]["start"], date(2025, 12, 29))
        self.assertEqual(result["weekly_activity"][-1]["documents_issued"], 2)
        self.assertTrue(result["weekly_activity"][-1]["in_progress"])
        self.assertEqual([result["deadlines"][key] for key in ("completed", "overdue", "upcoming", "other_pending")], [1, 0, 2, 1])
        self.assertEqual(len(result["monthly_billing"]), 6)
        self.assertEqual(result["monthly_billing"][-1]["adjusted_total"], "-120.02")
        self.assertEqual(result["monthly_billing"][-2]["adjusted_total"], "100.01")

    def test_query_count_does_not_scale_with_companies(self, _clock):
        """Compara consultas con una y varias empresas en ambos endpoints. @version 1.0"""
        FiscalProfile.objects.create(company=self.second, vat_condition=VATCondition.MONOTAX)
        for endpoint in ("summary", "analytics"):
            url = f"/api/dashboard/{endpoint}/"
            with CaptureQueriesContext(connection) as before:
                self.client.get(url)
            for index in range(4):
                company = self.add_company(f"Adicional {endpoint} {index}")
                FiscalProfile.objects.create(company=company, vat_condition=VATCondition.MONOTAX)
            with CaptureQueriesContext(connection) as after:
                self.client.get(url)
            self.assertEqual(len(before), len(after))

    def test_empty_scope_and_billing_availability(self, _clock):
        """Distingue un conjunto vacío de una empresa sin perfil fiscal. @version 1.0"""
        self.client.force_authenticate(self.other_user)
        summary = self.client.get("/api/dashboard/summary/").data
        self.assertEqual(summary["totals"]["active_companies"], 0)
        self.assertEqual(summary["totals"]["documents_draft"], 0)
        self.assertEqual(summary["recent_documents"], [])
        self.client.force_authenticate(self.user)
        analytics = self.client.get("/api/dashboard/analytics/", {"company_id": self.second.id}).data
        self.assertFalse(analytics["billing_available"])
        self.assertEqual(analytics["billing_coverage"]["status"], "unavailable")
        self.assertIsNone(analytics["weekly_activity"][0]["billing_subtotal"])
        self.assertIsNone(analytics["monthly_billing"])
        self.assertIsNone(analytics["weekly_activity"][0]["invoices_issued"])

    def test_posted_and_reversed_entries_and_multiple_currencies(self, _clock):
        """Cuenta sólo POSTED por fecha contable y separa monedas. @version 1.0"""
        entry = JournalEntry.objects.create(company=self.company, accounting_date=date(2025, 12, 22), description="A")
        entry._mark_posted()
        reversed_entry = JournalEntry.objects.create(company=self.company, accounting_date=date(2025, 12, 22), description="B")
        reversed_entry._mark_posted()
        reversed_entry._mark_reversed()
        for currency in ("ARS", "USD", "EUR", "BRL"):
            self.invoice(status=InvoiceStatus.ISSUED, issue_date=date(2026, 1, 1), total=Decimal("0.10"), currency=currency)
        result = self.client.get("/api/dashboard/analytics/", {"company_id": self.company.id}).data
        self.assertEqual(result["weekly_activity"][-2]["journal_entries_posted"], 1)
        self.assertEqual(result["weekly_activity"][-1]["journal_entries_posted"], 0)
        self.assertEqual(len(result["monthly_billing"]), 24)
        self.assertEqual({row["currency"] for row in result["monthly_billing"]}, {"ARS", "USD", "EUR", "BRL"})
        self.assertTrue(all(row["adjusted_total"] == "0.10" for row in result["monthly_billing"][-4:]))

    def test_monthly_deadline_categories_are_disjoint(self, clock):
        """Aplica los límites de mes y la ventana de siete días. @version 1.0"""
        clock.return_value = date(2026, 1, 15)
        for day, status in ((14, "pending"), (15, "pending"), (22, "pending"),
                            (23, "pending"), (14, "completed")):
            self.deadline(date(2026, 1, day), status=status)
        self.deadline(date(2025, 12, 31))
        counts = self.client.get("/api/dashboard/analytics/").data["deadlines"]
        self.assertEqual([counts[key] for key in ("completed", "overdue", "upcoming", "other_pending")], [1, 1, 2, 1])

    def test_summary_totals_match_company_rows(self, _clock):
        """Suma cada empresa una vez sin multiplicar relaciones. @version 1.0"""
        FiscalProfile.objects.create(company=self.second, vat_condition=VATCondition.MONOTAX)
        for company in (self.company, self.second):
            for _ in range(3):
                self.deadline(date(2025, 12, 31), company=company)
            JournalEntry.objects.create(company=company, accounting_date=date(2026, 1, 1), description="Borrador")
        self.invoice()
        self.credit()
        result = self.client.get("/api/dashboard/summary/").data
        for key in ("pending", "overdue", "upcoming", "journal_entries_draft", "invoices_draft", "credit_notes_draft", "documents_draft"):
            self.assertEqual(result["totals"][key], sum(row[key] for row in result["companies"]))
        self.assertEqual(result["totals"]["overdue"], 6)
        self.assertEqual(result["totals"]["documents_draft"], 2)

    def test_partial_and_unavailable_coverage(self, _clock):
        """Distingue subtotales parciales y ausencia de Billing en ambos endpoints. @version 1.0"""
        self.invoice(status=InvoiceStatus.ISSUED, issue_date=date(2026, 1, 1))
        analytics = self.client.get("/api/dashboard/analytics/").data
        self.assertEqual(analytics["billing_coverage"], {"companies_considered": 2, "companies_available": 1, "status": "partial"})
        self.assertIsNone(analytics["weekly_activity"][-1]["invoices_issued"])
        self.assertEqual(analytics["weekly_activity"][-1]["billing_subtotal"]["invoices_issued"], 1)
        self.client.force_authenticate(self.other_user)
        CompanyMember.objects.create(user=self.other_user, company=self.second, role=self.role)
        for endpoint in ("summary", "analytics"):
            result = self.client.get(f"/api/dashboard/{endpoint}/").data
            self.assertEqual(result["billing_coverage"], {"companies_considered": 1, "companies_available": 0, "status": "unavailable"})
            if endpoint == "summary":
                self.assertIsNone(result["billing_subtotal"])
                self.assertIsNone(result["totals"]["documents_draft"])
            else:
                self.assertIsNone(result["weekly_activity"][-1]["billing_subtotal"])

    def test_billing_subtotals_exclude_foreign_and_inactive_companies(self, _clock):
        """No agrega comprobantes de empresas ajenas o inactivas al alcance global. @version 1.0"""
        for company in (self.foreign, self.inactive):
            profile = FiscalProfile.objects.create(company=company, vat_condition=VATCondition.MONOTAX)
            point = assign_point_of_sale_number(profile)
            self.invoice(point_of_sale=point)
            self.invoice(point_of_sale=point, status=InvoiceStatus.ISSUED, issue_date=date(2026, 1, 1))
        self.invoice()
        self.invoice(status=InvoiceStatus.ISSUED, issue_date=date(2026, 1, 1))
        summary = self.client.get("/api/dashboard/summary/").data
        analytics = self.client.get("/api/dashboard/analytics/").data
        self.assertEqual(summary["billing_coverage"]["companies_available"], 1)
        self.assertEqual(summary["billing_subtotal"]["invoices_draft"], 1)
        self.assertEqual(analytics["weekly_activity"][-1]["billing_subtotal"]["invoices_issued"], 1)
