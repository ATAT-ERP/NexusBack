from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db.models import Count, F, OuterRef, Q, Subquery, Sum
from django.db.models.functions import TruncMonth, TruncWeek
from django.utils import timezone

from apps.accounting.enums import EntryStatus
from apps.accounting.models import JournalEntry
from apps.billing.enums.invoice import InvoiceStatus
from apps.billing.models import CreditNote, CreditNoteInvoice, FiscalProfile, Invoice
from apps.cloud.models import File
from apps.deadlines.models import Deadline


def business_date():
    """Usa la misma fecha de negocio que Deadlines. @version 1.0"""
    return timezone.localdate(timezone=ZoneInfo("America/Argentina/Buenos_Aires"))


def month_shift(value, offset):
    """Desplaza un mes calendario y devuelve su primer día. @version 1.0"""
    index = value.year * 12 + value.month - 1 + offset
    return date(index // 12, index % 12 + 1, 1)


def billing_coverage(company_count, profile_count):
    """Describe la cobertura sin presentar un subtotal como total. @version 1.0"""
    if company_count == profile_count:
        status = "complete"
    elif profile_count:
        status = "partial"
    else:
        status = "unavailable"
    return {"companies_considered": company_count, "companies_available": profile_count, "status": status}


def summary(user, companies, company_id):
    """Agrupa dominios y expone cobertura de Billing. @version 1.1"""
    today = business_date()
    rows = list(companies.order_by("name", "id").values("id", "name", "is_active"))
    ids = [row["id"] for row in rows]
    profiles = set(FiscalProfile.objects.filter(company_id__in=ids).values_list("company_id", flat=True))
    deadlines = Deadline.objects.filter(owner=user, company_id__in=ids)
    pending = Q(status=Deadline.Status.PENDING)
    soon = Q(due_date__gte=today, due_date__lte=today + timedelta(days=7))
    deadline_counts = {row["company_id"]: row for row in deadlines.values("company_id").annotate(
        pending=Count("id", filter=pending),
        overdue=Count("id", filter=pending & Q(due_date__lt=today)),
        upcoming=Count("id", filter=pending & soon),
    )}
    billing_path = "point_of_sale__fiscal_profile__company_id"
    invoice_counts = dict(Invoice.objects.filter(**{billing_path + "__in": ids}, status=InvoiceStatus.DRAFT)
                          .values_list(billing_path).annotate(total=Count("id")))
    credit_counts = dict(CreditNote.objects.filter(**{billing_path + "__in": ids}, status=InvoiceStatus.DRAFT)
                         .values_list(billing_path).annotate(total=Count("id")))
    entry_counts = dict(JournalEntry.objects.filter(company_id__in=ids, status=EntryStatus.DRAFT)
                        .values_list("company_id").annotate(total=Count("id")))
    for row in rows:
        pk = row["id"]
        counts = deadline_counts.get(pk, {})
        row.update(pending=counts.get("pending", 0), overdue=counts.get("overdue", 0),
                   upcoming=counts.get("upcoming", 0), journal_entries_draft=entry_counts.get(pk, 0))
        row["billing_available"] = pk in profiles
        row["invoices_draft"] = invoice_counts.get(pk, 0) if pk in profiles else None
        row["credit_notes_draft"] = credit_counts.get(pk, 0) if pk in profiles else None
        row["documents_draft"] = row["invoices_draft"] + row["credit_notes_draft"] if pk in profiles else None
    available = all(row["billing_available"] for row in rows)
    totals = {key: sum(row[key] for row in rows) for key in ("pending", "overdue", "upcoming", "journal_entries_draft")}
    totals["active_companies"] = sum(row["is_active"] for row in rows)
    totals["billing_available"] = available
    for key in ("invoices_draft", "credit_notes_draft", "documents_draft"):
        totals[key] = sum(row[key] for row in rows) if available else None
    coverage = billing_coverage(len(rows), len(profiles))
    subtotal = {key: sum(row[key] for row in rows if row["billing_available"])
                for key in ("invoices_draft", "credit_notes_draft", "documents_draft")}
    if coverage["status"] == "unavailable":
        subtotal = None
    upcoming = list(deadlines.filter(pending, due_date__gte=today).order_by("due_date", "id")
                    .values("id", "name", "due_date", "company_id", "company__name", "status")[:5])
    files = list(File.objects.filter(company_id__in=ids).order_by("-created_at", "-id")
                 .values("id", "name", "original_name", "mime_type", "created_at", "company_id", "company__name")[:5])
    return {"company_id": company_id, "business_date": today, "totals": totals,
            "billing_coverage": coverage, "billing_subtotal": subtotal,
            "companies": rows if company_id is None else [], "upcoming_deadlines": upcoming, "recent_documents": files}


def analytics(user, companies, company_id):
    """Calcula series limitadas y cobertura para el alcance autorizado. @version 1.1"""
    today = business_date()
    ids = list(companies.values_list("id", flat=True))
    profiles = set(FiscalProfile.objects.filter(company_id__in=ids).values_list("company_id", flat=True))
    billing_available = len(profiles) == len(ids)
    coverage = billing_coverage(len(ids), len(profiles))
    monday = today - timedelta(days=today.weekday())
    first_week = monday - timedelta(weeks=3)
    last_week = monday + timedelta(days=6)
    path = "point_of_sale__fiscal_profile__company_id__in"
    credited = (CreditNoteInvoice.objects.filter(
        invoice_id=OuterRef("pk"), credit_note__status=InvoiceStatus.ISSUED,
        credit_note__issue_date__isnull=False, credit_note__number__isnull=False,
    ).values("invoice_id").annotate(amount=Sum("total")).values("amount"))
    invoices = (Invoice.objects.filter(**{path: ids})
                .annotate(credited_total=Subquery(credited))
                .filter(Q(status=InvoiceStatus.ISSUED) | Q(
                    status=InvoiceStatus.CANCELLED, issue_date__isnull=False,
                    number__isnull=False, total__gt=0, credited_total=F("total"))))
    credits = CreditNote.objects.filter(**{path: ids}, status=InvoiceStatus.ISSUED)

    def weekly(queryset, field):
        """Cuenta hechos por lunes de semana en el rango solicitado. @version 1.0"""
        return {row["week"]: row["total"] for row in queryset.filter(**{
            field + "__gte": first_week, field + "__lte": last_week,
        }).annotate(week=TruncWeek(field)).values("week").annotate(total=Count("id"))}

    invoice_weeks = weekly(invoices, "issue_date") if coverage["status"] != "unavailable" else {}
    credit_weeks = weekly(credits, "issue_date") if coverage["status"] != "unavailable" else {}
    entry_weeks = weekly(JournalEntry.objects.filter(company_id__in=ids, status=EntryStatus.POSTED), "accounting_date")
    weeks = []
    for index in range(4):
        start = first_week + timedelta(weeks=index)
        inv, credit = invoice_weeks.get(start, 0), credit_weeks.get(start, 0)
        weeks.append({"start": start, "end": start + timedelta(days=6), "in_progress": start == monday,
                      "invoices_issued": inv if billing_available else None,
                      "credit_notes_issued": credit if billing_available else None,
                      "documents_issued": inv + credit if billing_available else None,
                      "billing_subtotal": {"invoices_issued": inv, "credit_notes_issued": credit,
                                           "documents_issued": inv + credit} if coverage["status"] != "unavailable" else None,
                      "journal_entries_posted": entry_weeks.get(start, 0)})
    start_month = today.replace(day=1)
    end_month = today.replace(day=monthrange(today.year, today.month)[1])
    pending = Q(status=Deadline.Status.PENDING)
    counts = Deadline.objects.filter(owner=user, company_id__in=ids, due_date__range=(start_month, end_month)).aggregate(
        completed=Count("id", filter=Q(status=Deadline.Status.COMPLETED)),
        overdue=Count("id", filter=pending & Q(due_date__lt=today)),
        upcoming=Count("id", filter=pending & Q(due_date__gte=today, due_date__lte=today + timedelta(days=7))),
        other_pending=Count("id", filter=pending & Q(due_date__gt=today + timedelta(days=7))),
    )
    monthly = None
    if company_id is not None and billing_available:
        first_month = month_shift(today, -5)
        def amounts(queryset):
            """Suma importes por mes de emisión y moneda. @version 1.0"""
            return {(row["month"], row["currency"]): row["amount"] for row in queryset.filter(
                issue_date__range=(first_month, end_month)).annotate(month=TruncMonth("issue_date"))
                .values("month", "currency").annotate(amount=Sum("total"))}
        invoice_amounts, credit_amounts = amounts(invoices), amounts(credits)
        currencies = sorted({currency for _, currency in set(invoice_amounts) | set(credit_amounts)})
        monthly = []
        for offset in range(6):
            month = month_shift(first_month, offset)
            for currency in currencies:
                inv = invoice_amounts.get((month, currency), Decimal("0.00"))
                credit = credit_amounts.get((month, currency), Decimal("0.00"))
                monthly.append({"month": month, "currency": currency, "invoices_total": str(inv),
                                "credit_notes_total": str(credit), "adjusted_total": str(inv - credit)})
    return {"company_id": company_id, "business_date": today, "timezone": "America/Argentina/Buenos_Aires",
            "billing_available": billing_available, "billing_coverage": coverage, "weekly_activity": weeks,
            "deadlines": {"start": start_month, "end": end_month, **counts}, "monthly_billing": monthly}
