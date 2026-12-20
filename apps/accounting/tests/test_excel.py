import csv
from io import BytesIO, StringIO
from zipfile import ZIP_DEFLATED, ZipFile
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook, load_workbook
from rest_framework.test import APIClient

from apps.accounting.models import JournalEntry, JournalLine
from apps.accounting.tests.test_manual_journal_entries import ManualJournalEntryTests


class ExcelJournalEntryTests(ManualJournalEntryTests):
    """Ejercita la importación y descarga con el circuito real de Accounting. @version 1.0"""

    def workbook_file(self, rows=None, sheet_name="Movimientos", headers=None):
        """Construye un archivo de movimientos en memoria. @version 1.0"""
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = sheet_name
        sheet.append(headers or ["Código de cuenta", "Descripción", "Debe", "Haber"])
        for row in rows if rows is not None else [(self.cash.code, "Caja", 100.25, None), (self.capital.code, "Capital", None, 100.25)]:
            sheet.append(row)
        output = BytesIO()
        workbook.save(output)
        return SimpleUploadedFile("asiento.xlsx", output.getvalue())

    def import_file(self, file):
        """Envía el archivo y la cabecera manual. @version 1.0"""
        return self.client.post(self.entries_url + "import/", {"file": file, "accounting_date": "2026-11-02", "description": "Aporte"}, format="multipart")

    def test_preview_template_and_save_only_when_requested(self):
        """Previsualiza la plantilla sin persistir y guarda un solo borrador. @version 1.0"""
        template = self.client.get(self.entries_url + "template/")
        book = load_workbook(BytesIO(template.content))
        sheet = book["Movimientos"]
        for index, values in enumerate(((self.cash.code, "Caja", 100.25, None), (self.capital.code, "Capital", None, 100.25)), 2):
            for column, value in enumerate(values, 1):
                sheet.cell(index, column, value)
        output = BytesIO()
        book.save(output)
        response = self.client.post(self.entries_url + "import/preview/", {"file": SimpleUploadedFile("plantilla.xlsx", output.getvalue())}, format="multipart")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["lines"], [
            {"account": self.cash.pk, "description": "Caja", "debit": "100.25", "credit": "0.00"},
            {"account": self.capital.pk, "description": "Capital", "debit": "0.00", "credit": "100.25"},
        ])
        self.assertFalse(JournalEntry.objects.exists())
        self.assertFalse(JournalLine.objects.exists())
        saved = self.client.post(self.entries_url, {"accounting_date": "2026-11-02", "description": "Aporte", "lines": response.data["lines"]}, format="json")
        self.assertEqual(saved.status_code, 201, saved.data)
        self.assertEqual(JournalEntry.objects.count(), 1)
        self.assertEqual(JournalLine.objects.count(), 2)
        self.assertEqual(self.client.post(self.entries_url + str(saved.data["id"]) + "/publish/").status_code, 200)

    def test_preview_unbalanced_and_invalid_accounts(self):
        """Acepta desbalance y rechaza cuentas inválidas por fila sin persistir. @version 1.0"""
        url = self.entries_url + "import/preview/"
        response = self.client.post(url, {"file": self.workbook_file(rows=[(self.cash.code, "Caja", 10, None)])}, format="multipart")
        self.assertEqual(response.status_code, 200, response.data)
        self.capital.is_active = False
        self.capital.save()
        self.foreign.code = "solo-ajena"
        self.foreign.save()
        rows = [("inexistente", "x", 1, None), (self.capital.code, "x", 1, None), ("solo-ajena", "x", 1, None)]
        response = self.client.post(url, {"file": self.workbook_file(rows=rows)}, format="multipart")
        self.assertEqual(response.status_code, 400)
        self.assertEqual([str(row["row"]) for row in response.data["rows"]], ["2", "3", "4"])
        self.assertTrue(all("account" in row["fields"] for row in response.data["rows"]))
        self.assertFalse(JournalEntry.objects.exists())
        self.assertFalse(JournalLine.objects.exists())

    def test_preview_requires_authentication_and_company_membership(self):
        """Exige autenticación y acceso a la compañía. @version 1.0"""
        url = self.entries_url + "import/preview/"
        self.assertEqual(APIClient().post(url, {}, format="multipart").status_code, 401)
        foreign_url = f"/api/accounting/companies/{self.other_company.pk}/journal-entries/import/preview/"
        self.assertEqual(self.client.post(foreign_url, {"file": self.workbook_file()}, format="multipart").status_code, 403)

    def test_template_and_access(self):
        """Incluye sólo cuentas activas propias y conserva códigos textuales. @version 1.0"""
        self.cash.code = "001.01"
        self.cash.save()
        self.capital.is_active = False
        self.capital.save()
        url = self.entries_url + "template/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        book = load_workbook(BytesIO(response.content))
        self.assertEqual(book.sheetnames, ["Movimientos", "Plan de cuentas"])
        self.assertEqual([c.value for c in book["Movimientos"][1]], ["Código de cuenta", "Descripción", "Debe", "Haber"])
        self.assertEqual(list(book["Plan de cuentas"].values)[1:], [("001.01", "Caja", self.cash.account_type)])
        self.assertEqual(self.client.get(f"/api/accounting/companies/{self.other_company.pk}/journal-entries/template/").status_code, 403)
        self.assertEqual(APIClient().get(url).status_code, 401)

    def test_import_publish_and_reports(self):
        """Importa la plantilla real y comprueba sus efectos en consultas y CSV. @version 1.1"""
        self.cash.code = "001.01"
        self.cash.save()
        template = self.client.get(self.entries_url + "template/")
        book = load_workbook(BytesIO(template.content))
        sheet = book["Movimientos"]
        for index, values in enumerate((("001.01", "Caja", 100.25, None), (self.capital.code, "Capital", None, 100.25)), 2):
            for column, value in enumerate(values, 1):
                sheet.cell(index, column, value)
        output = BytesIO()
        book.save(output)
        response = self.import_file(SimpleUploadedFile("plantilla.xlsx", output.getvalue()))
        self.assertEqual(response.status_code, 201, response.data)
        entry = response.data
        self.assertEqual((entry["status"], entry["number"], entry["currency"], entry["accounting_date"], entry["description"]), ("DRAFT", 1, "ARS", "2026-11-02", "Aporte"))
        self.assertEqual([line["account_code"] for line in entry["lines"]], ["001.01", self.capital.code])
        self.assertEqual([(line["debit"], line["credit"]) for line in entry["lines"]], [("100.25", "0.00"), ("0.00", "100.25")])
        self.assertEqual(JournalEntry.objects.get(pk=entry["id"]).company, self.company)
        detail = self.client.get(self.drafts_url + str(entry["id"]) + "/")
        self.assertEqual(detail.data, entry)
        urls = [self.base + "reports/daily-journal/", self.base + f"reports/general-ledger/{self.cash.pk}/", self.base + "reports/trial-balance/"]
        self.assertEqual(self.client.get(self.entries_url).data, [])
        for url in urls:
            self.assertEqual(self.client.get(url).data, [])
            csv_rows = list(csv.reader(StringIO(self.client.get(url + "export/").content.decode("utf-8-sig"))))
            self.assertEqual(len(csv_rows), 1)
        self.assertEqual(self.client.post(self.entries_url + str(entry["id"]) + "/publish/").status_code, 200)
        history = self.client.get(self.entries_url).data
        self.assertEqual([(row["id"], row["status"]) for row in history], [(entry["id"], "POSTED")])
        diary, ledger, trial = [self.client.get(url).data for url in urls]
        self.assertEqual([(line["account_code"], line["debit"], line["credit"]) for line in diary[0]["lines"]], [("001.01", "100.25", "0.00"), (self.capital.code, "0.00", "100.25")])
        self.assertEqual((ledger[0]["debit"], ledger[0]["credit"], ledger[0]["balance"]), ("100.25", "0.00", "100.25"))
        by_account = {row["account"]: row for row in trial}
        self.assertEqual((by_account[self.cash.pk]["total_debit"], by_account[self.cash.pk]["balance"]), ("100.25", "100.25"))
        self.assertEqual((by_account[self.capital.pk]["total_credit"], by_account[self.capital.pk]["balance"]), ("100.25", "-100.25"))
        exports = [list(csv.reader(StringIO(self.client.get(url + "export/").content.decode("utf-8-sig")))) for url in urls]
        self.assertEqual([row[5:10] for row in exports[0][1:]], [["001.01", "Caja", "Caja", "100.25", "0.00"], [self.capital.code, "Capital", "Capital", "0.00", "100.25"]])
        self.assertEqual(exports[1][1][-3:], ["100.25", "0.00", "100.25"])
        self.assertEqual({row[0]: row[2:] for row in exports[2][1:]}, {"001.01": ["100.25", "0.00", "100.25"], self.capital.code: ["0.00", "100.25", "-100.25"]})

    def test_invalid_files_and_rows_do_not_persist(self):
        """Rechaza archivos y filas inválidos sin guardar asientos. @version 1.0"""
        files = [SimpleUploadedFile("mal.xlsx", b"incorrecto"), SimpleUploadedFile("mal.xls", b"x"), self.workbook_file(sheet_name="Otra"), self.workbook_file(headers=["incorrecto"]), self.workbook_file(rows=[]), self.workbook_file(rows=[("desconocida", "x", 1, None), (self.cash.code, "x", "=1+1", None)]), self.workbook_file(rows=[(self.cash.code, "x", 1, 1)]), self.workbook_file(rows=[(self.cash.code, "x", 1.001, None)])]
        for file in files:
            with self.subTest(name=file.name):
                self.assertEqual(self.import_file(file).status_code, 400)
                self.assertFalse(JournalEntry.objects.exists())
                self.assertFalse(JournalLine.objects.exists())

    def test_creation_failure_rolls_back(self):
        """Revierte cabecera y líneas ante un fallo en el segundo movimiento. @version 1.0"""
        original = JournalLine.objects.create
        calls = []
        def fail_second(**kwargs):
            calls.append(1)
            if len(calls) == 2:
                from django.core.exceptions import ValidationError
                raise ValidationError({"account": "Error"})
            return original(**kwargs)
        with patch.object(JournalLine.objects, "create", side_effect=fail_second):
            self.assertEqual(self.import_file(self.workbook_file()).status_code, 400)
        self.assertFalse(JournalEntry.objects.exists())
        self.assertFalse(JournalLine.objects.exists())

    def test_row_errors_and_unbalanced_draft(self):
        """Identifica filas inválidas y difiere el balance hasta publicar. @version 1.0"""
        self.capital.is_active = False
        self.capital.save()
        rows = [(None, "x", 1, None), (self.capital.code, "x", 1, None),
                (self.cash.code, "x", -1, None), (self.cash.code, "x", None, None),
                (self.cash.code, "x", "texto", None)]
        response = self.import_file(self.workbook_file(rows=rows))
        self.assertEqual(response.status_code, 400)
        self.assertEqual([str(item["row"]) for item in response.data["rows"]], ["2", "3", "4", "5", "6"])
        self.assertFalse(JournalEntry.objects.exists())
        response = self.import_file(self.workbook_file(rows=[(self.cash.code, "x", 10, None)]))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(self.client.post(self.entries_url + str(response.data["id"]) + "/publish/").status_code, 400)

    def test_import_authorization(self):
        """Exige autenticación y membresía antes de procesar archivos. @version 1.0"""
        url = f"/api/accounting/companies/{self.other_company.pk}/journal-entries/import/"
        self.assertEqual(self.client.post(url, {}, format="multipart").status_code, 403)
        self.assertEqual(APIClient().post(self.entries_url + "import/", {}, format="multipart").status_code, 401)

    def test_template_without_accounts(self):
        """Genera la plantilla vacía para una compañía sin plan configurado. @version 1.0"""
        self.cash.delete()
        self.capital.delete()
        response = self.client.get(self.entries_url + "template/")
        self.assertEqual(response.status_code, 200)
        book = load_workbook(BytesIO(response.content))
        self.assertEqual(list(book["Plan de cuentas"].values), [("Código", "Nombre", "Tipo de cuenta")])

    def test_file_limits_and_macros(self):
        """Rechaza límites y macros antes de persistir datos. @version 1.0"""
        oversized = SimpleUploadedFile("grande.xlsx", b"x" * (5 * 1024 * 1024 + 1))
        expanded = BytesIO()
        with ZipFile(expanded, "w", ZIP_DEFLATED) as archive:
            archive.writestr("large.xml", b"0" * (30 * 1024 * 1024 + 1))
        macro = BytesIO(self.workbook_file().read())
        with ZipFile(macro, "a", ZIP_DEFLATED) as archive:
            archive.writestr("xl/vbaProject.bin", b"macro")
        too_many = self.workbook_file(rows=[(self.cash.code, "x", 1, None)] * 5001)
        for file in (oversized, SimpleUploadedFile("expandido.xlsx", expanded.getvalue()), SimpleUploadedFile("macro.xlsx", macro.getvalue()), too_many):
            with self.subTest(file=file.name):
                response = self.import_file(file)
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn("file", response.data)
                self.assertFalse(JournalEntry.objects.exists())
                self.assertFalse(JournalLine.objects.exists())

    def test_foreign_code_and_formulas(self):
        """Rechaza cuentas ajenas y fórmulas en cada campo importado. @version 1.0"""
        self.foreign.code = "solo-ajena"
        self.foreign.save()
        for position in range(4):
            row = [self.cash.code, "Caja", 1, None]
            row[position] = "=1+1"
            response = self.import_file(self.workbook_file(rows=[row]))
            self.assertEqual(response.status_code, 400, response.data)
            self.assertIn("formula", response.data["rows"][0]["fields"])
        response = self.import_file(self.workbook_file(rows=[("solo-ajena", "x", 1, None)]))
        self.assertEqual(response.status_code, 400)
        self.assertIn("account", response.data["rows"][0]["fields"])
        self.assertFalse(JournalEntry.objects.exists())
        self.assertFalse(JournalLine.objects.exists())
