from openpyxl import Workbook
from openpyxl.styles import Font

from apps.accounting.excel import HEADERS
from apps.accounting.models import Account


def create_template(company):
    """
    Genera la plantilla con las cuentas activas de la compañía.
    @version 1.0
    @author Agustin
    """
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Movimientos"
    sheet.append(HEADERS)
    for row in sheet.iter_rows(min_row=2, max_row=501, min_col=1, max_col=4):
        row[0].number_format = "@"
        row[2].number_format = row[3].number_format = '#,##0.00'
    accounts = workbook.create_sheet("Plan de cuentas")
    accounts.append(("Código", "Nombre", "Tipo de cuenta"))
    for account in Account.objects.filter(company=company, is_active=True).order_by("code"):
        accounts.append((account.code, account.name, account.account_type))
        accounts.cell(accounts.max_row, 1).number_format = "@"
    for tab, widths in ((sheet, (24, 48, 20, 20)), (accounts, (24, 48, 22))):
        for cell in tab[1]:
            cell.font = Font(bold=True)
        for index, width in enumerate(widths, 1):
            tab.column_dimensions[chr(64 + index)].width = width
        tab.freeze_panes = "A2"
    return workbook
