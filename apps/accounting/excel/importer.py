from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError

from openpyxl import load_workbook
from rest_framework import serializers

from apps.accounting.excel import HEADERS
from apps.accounting.models import Account
from apps.accounting.serializers.journal_entry import JournalLineSerializer

MAX_FILE_SIZE = 5 * 1024 * 1024
MAX_UNCOMPRESSED_SIZE = 30 * 1024 * 1024
MAX_ROWS = 5000


def read_lines(uploaded, company):
    """
    Lee y valida los movimientos del archivo de la compañía.
    @version 1.0
    @author Agustin
    """
    if not uploaded or not uploaded.name.lower().endswith(".xlsx") or not uploaded.size or uploaded.size > MAX_FILE_SIZE:
        raise serializers.ValidationError({"file": "Se requiere un archivo .xlsx no vacío de hasta 5 MB."})
    try:
        with ZipFile(uploaded) as archive:
            files = archive.infolist()
            if (sum(item.file_size for item in files) > MAX_UNCOMPRESSED_SIZE
                    or any("vbaproject" in item.filename.lower() or item.filename.lower().endswith(".bin") for item in files)):
                raise serializers.ValidationError({"file": "El archivo contiene macros o excede el tamaño descomprimido permitido."})
        uploaded.seek(0)
        workbook = load_workbook(uploaded, read_only=True, data_only=False, keep_links=False)
        if "Movimientos" not in workbook.sheetnames:
            raise serializers.ValidationError({"file": "Falta la hoja Movimientos."})
        sheet = workbook["Movimientos"]
        if sheet.max_row > MAX_ROWS + 1 or sheet.max_column > 4:
            raise serializers.ValidationError({"file": "La hoja excede 5000 filas o contiene columnas adicionales."})
        rows = sheet.iter_rows(min_col=1, max_col=4)
        header = next(rows, ())
        if tuple(cell.value for cell in header) != HEADERS:
            raise serializers.ValidationError({"file": "Los encabezados de Movimientos son incorrectos."})
        accounts = {a.code: a for a in Account.objects.filter(company=company)}
        lines, errors = [], []
        for number, row in enumerate(rows, 2):
            values = [cell.value for cell in row]
            if all(value is None for value in values):
                continue
            fields = {}
            if any(cell.data_type == "f" for cell in row):
                fields["formula"] = ["No se permiten fórmulas en los movimientos."]
            code, description, debit, credit = values
            account = accounts.get(code) if isinstance(code, str) else None
            if not isinstance(code, str) or not code.strip():
                fields["account"] = ["El código de cuenta es obligatorio y debe ser texto."]
            elif account is None:
                fields["account"] = ["El código de cuenta no existe en la compañía."]
            elif not account.is_active:
                fields["account"] = ["La cuenta está inactiva."]
            line = JournalLineSerializer(data={"account": account.pk if account else None, "description": description, "debit": debit if debit is not None else 0, "credit": credit if credit is not None else 0})
            if not line.is_valid():
                fields.update(line.errors)
            else:
                d, c = line.validated_data["debit"], line.validated_data["credit"]
                if d < 0 or c < 0 or (d > 0) == (c > 0):
                    fields["amount"] = ["Indique un importe positivo en Debe o Haber y cero en el otro."]
            if fields:
                errors.append({"row": number, "fields": fields})
            else:
                lines.append({"account": account.pk, "description": description, "debit": debit if debit is not None else 0, "credit": credit if credit is not None else 0})
        workbook.close()
    except (BadZipFile, OSError, ValueError, KeyError, EOFError, TypeError, ParseError) as error:
        raise serializers.ValidationError({"file": "El archivo Excel es inválido o incompatible."}) from error
    if errors:
        raise serializers.ValidationError({"rows": errors})
    if not lines:
        raise serializers.ValidationError({"file": "La hoja no contiene movimientos."})
    return lines
