# Módulo `accounting`

## Finalidad

`accounting` mantiene el registro contable histórico de una Company: plan de
cuentas, asientos y movimientos. Los asientos publicados son inmutables y las
reversiones se conservan como asientos nuevos, de modo que el efecto económico
final siempre pueda reconstruirse a partir de los movimientos registrados.

La información histórica se consulta directamente sobre `JournalEntry`,
`JournalLine` y `Account`: no existen modelos, saldos almacenados ni tablas
propias de reportes. Cada consulta contable se calcula en el momento de la
petición.

El label de la aplicación Django es `accounting` (`apps.accounting`).

## Modelo actual

### Account (`accounting_accounts`)

| Campo | Descripción |
| --- | --- |
| `id` | Clave primaria entera. |
| `company` | Clave foránea a la Company propietaria del plan de cuentas. |
| `code` | Código de la cuenta; único dentro de la Company. |
| `name` | Nombre de la cuenta. |
| `account_type` | `ASSET`, `LIABILITY`, `EQUITY`, `REVENUE` o `EXPENSE`. |
| `is_active` | Las cuentas inactivas no reciben movimientos normales; pueden reutilizarse en una reversión interna. |
| `created_at`, `updated_at` | Timestamps administrados por Django. |

`code`, `name` y `account_type` permanecen editables mientras la cuenta no tenga
movimientos en asientos `POSTED` o `REVERSED`; las referencias de borradores no
los bloquean. Después del primer uso histórico, esos campos quedan protegidos.
`is_active` continúa siendo modificable. Desactivar una cuenta no impide consultar
su historial ni revertirlo.

### JournalEntry (`accounting_journal_entries`)

| Campo | Descripción |
| --- | --- |
| `company` | Clave foránea a la Company del asiento. |
| `number` | Número correlativo asignado por Company al crear; no editable. |
| `accounting_date` | Fecha contable del asiento. |
| `description` | Concepto del asiento. |
| `status` | `DRAFT` (defecto), `POSTED` o `REVERSED`. |
| `source_type` | Origen: `MANUAL` (defecto), `INVOICE`, `PAYMENT` o `IMPORT`. |
| `source_id` | Identificador del origen, opcional. |
| `currency` | Moneda; actualmente sólo `ARS`. |
| `created_by` | Usuario que registró el asiento; puede ser `null`. |
| `reversal_of` | Asiento revertido por éste; sólo en las reversiones. |
| `metadata` | JSON opcional. |
| `created_at`, `updated_at` | Timestamps administrados por Django. |

Restricciones: `number` es único por Company y `(company, source_type,
source_id)` es único cuando `source_id` está informado.
Una vez creado el asiento, `number` y `company` no pueden modificarse mediante
`save()`, `update()` ni `bulk_update()`. La numeración se asigna exclusivamente
durante la creación normal; `bulk_create()` no está soportado para asientos.

### JournalLine (`accounting_journal_lines`)

| Campo | Descripción |
| --- | --- |
| `journal_entry` | Clave foránea al asiento; sus movimientos se eliminan en cascada. |
| `account` | Cuenta de la misma Company que el asiento; debe estar activa salvo en la reversión interna. |
| `description` | Concepto del movimiento. |
| `debit` | Importe del Debe; `0` cuando el movimiento es de Haber. |
| `credit` | Importe del Haber; `0` cuando el movimiento es de Debe. |

Una fila no puede tener Debe y Haber a la vez ni ambos en cero (constraint
`journal_line_debit_or_credit`).

## Estados del asiento

```text
DRAFT ──publish──▶ POSTED ──reverse──▶ REVERSED
```

| Estado | Significado |
| --- | --- |
| `DRAFT` | Borrador editable y eliminable. No integra el historial ni afecta ningún reporte contable. |
| `POSTED` | Publicado: inmutable y parte del historial contable válido. |
| `REVERSED` | Asiento original de una reversión. Se conserva con sus movimientos; la reversión publicada los refleja en espejo. |

Las transiciones sólo pueden ejecutarse mediante los services de publicación y
reversión: ni `save()` ni el ORM permiten cambiar el estado.

## Estructura actual

```text
apps/accounting/
├── excel/
│   ├── importer.py
│   └── template.py
├── enums/
│   ├── account_type.py
│   ├── currency.py
│   ├── entry_origin.py
│   └── entry_status.py
├── migrations/
├── models/
│   ├── account.py
│   ├── journal_entry.py
│   └── journal_line.py
├── serializers/
│   ├── account.py
│   └── journal_entry.py
├── services/
│   └── journal_entry.py
├── tests/
│   ├── test_accounts.py
│   ├── test_excel.py
│   ├── test_journal_entries.py
│   ├── test_journal_entry_publication.py
│   ├── test_journal_entry_reversal.py
│   ├── test_manual_journal_entries.py
│   ├── test_report_exports.py
│   └── test_reports.py
├── apps.py
├── urls.py
└── views.py
```

## Endpoints actuales

```text
GET    /api/accounting/companies/<uuid>/accounts/
POST   /api/accounting/companies/<uuid>/accounts/
GET    /api/accounting/companies/<uuid>/accounts/<id>/
PUT    /api/accounting/companies/<uuid>/accounts/<id>/
PATCH  /api/accounting/companies/<uuid>/accounts/<id>/

POST   /api/accounting/companies/<uuid>/journal-entries/<id>/publish/
POST   /api/accounting/companies/<uuid>/journal-entries/<id>/reverse/

GET    /api/accounting/companies/<uuid>/journal-entries/
POST   /api/accounting/companies/<uuid>/journal-entries/
GET    /api/accounting/companies/<uuid>/journal-entries/drafts/
GET    /api/accounting/companies/<uuid>/journal-entries/drafts/<id>/
GET    /api/accounting/companies/<uuid>/journal-entries/<id>/
GET    /api/accounting/companies/<uuid>/reports/daily-journal/
GET    /api/accounting/companies/<uuid>/reports/general-ledger/<account_id>/
GET    /api/accounting/companies/<uuid>/reports/trial-balance/
```

Todos exigen `Authorization: Bearer <access_token>` y membership del usuario en
la Company de la URL; sin membership la respuesta es `403 Forbidden`. No existe
paginación: los listados devuelven colecciones planas.

La API permite crear asientos manuales con movimientos y recuperar borradores.
No hay endpoints de edición ni eliminación de asientos o movimientos.

### Plan de cuentas

- `GET .../accounts/` lista las cuentas ordenadas por `code`; acepta los filtros
  opcionales `account_type` e `is_active`.
- `POST .../accounts/` crea una cuenta dentro de la Company de la URL. El
  `code` debe ser único por Company (`400`, `NEX-ACC-001` si se repite, incluso
  ante una colisión de unicidad posterior a la validación); el `company` enviado en
  el body se ignora.
- `GET/PUT/PATCH .../accounts/<id>/` consulta o actualiza una cuenta. `PUT` exige
  los campos `code`, `name` y `account_type`; `PATCH` permite enviar sólo los campos
  que se quieren cambiar. Omitir `is_active` en cualquiera de las actualizaciones
  conserva su valor actual. No existe
  `DELETE` (`405`); la baja se hace con `is_active = false`.
  Cambiar `code`, `name` o `account_type` de una cuenta con movimientos en asientos
  `POSTED` o `REVERSED` devuelve `400`, `NEX-ACC-002`. Las cuentas usadas sólo en
  borradores siguen siendo editables y `is_active` permanece modificable.

### Alta manual y recuperación de borradores

`POST .../journal-entries/` crea un asiento con origen `MANUAL`, estado `DRAFT`,
Company tomada de la URL, usuario autenticado como `created_by` y número generado
por el modelo. Responde `201` con el mismo contrato del detalle (cabecera y
`lines`, incluidos `id`, `number` y `status`). Ejemplo de solicitud:

```json
{
  "accounting_date": "2026-11-02",
  "description": "Aporte inicial de capital",
  "currency": "ARS",
  "lines": [
    {
      "account": 10,
      "description": "Ingreso en caja",
      "debit": "100000.00",
      "credit": "0.00"
    },
    {
      "account": 20,
      "description": "Aporte de capital",
      "debit": "0.00",
      "credit": "100000.00"
    }
  ]
}
```

`accounting_date`, `description` y `lines` son obligatorios; cada movimiento
exige `account` (ID entero) y `description` no vacía según el modelo.
`currency` es opcional y usa `ARS`; actualmente no se admiten otras monedas.

Las facturas de Billing en moneda extranjera se contabilizan en ARS con la cotización histórica del comprobante. Billing convierte el total y el IVA a centavos con `ROUND_HALF_UP` y determina ingresos por diferencia; el asiento y los reportes de Accounting no almacenan ni consultan moneda extranjera. Si la conversión no es representable, la emisión se revierte. Las notas de crédito no generan asientos automáticos.
Omitir `debit` o `credit` usa el cero del modelo. Los campos internos enviados
por el cliente (`company`, `number`, `status`, `source_type`, `source_id`,
`created_by`, `reversal_of`, etc.) se ignoran y no controlan el alta.

Se guardan cabecera y movimientos en una transacción. Las líneas reutilizan
`JournalLine.save()` y `full_clean()`: cuenta existente, activa y de la misma
Company, importes con hasta 18 dígitos y 2 decimales y exactamente un lado
positivo. Una línea inválida devuelve `400` con errores DRF y revierte todo el
asiento. `lines: []`, un solo movimiento o un asiento desbalanceado son válidos
como borrador; las reglas de publicación permanecen en el service existente.

- `GET .../journal-entries/drafts/` devuelve una colección plana de borradores
  de la Company autorizada, ordenada por `accounting_date` y `number`, con el
  formato de cabecera del historial.
- `GET .../journal-entries/drafts/<id>/` devuelve el detalle con `lines`,
  `account`, `account_code` y `account_name`. Un ID ajeno o ya publicado devuelve
  `404`. Ambos endpoints exigen la autenticación y membership habituales.
- Para publicar, usar el `id` devuelto en
  `POST .../journal-entries/<id>/publish/`. Después, el asiento deja las
  consultas de borradores e integra el historial y los reportes actuales.

Estas rutas no habilitan edición ni eliminación y no alteran el contrato del
historial, sus filtros ni los reportes. No dependen de Billing.

### Publicación y reversión de asientos

- `POST .../journal-entries/<id>/publish/` publica un borrador y responde
  `200` con `{"id", "number", "status"}`. Valida que tenga al menos dos
  movimientos, que todas las cuentas pertenezcan a la Company y estén activas y
  que la suma del Debe sea igual a la del Haber; cualquier incumplimiento
  responde `400` y el asiento sigue en `DRAFT`.
- `POST .../journal-entries/<id>/reverse/` crea y publica el asiento espejo
  (importes intercambiados, `accounting_date` del día, `reversal_of` apuntando al
  original) y marca el original como `REVERSED`. Responde `200` con el asiento de
  reversión. Sólo acepta asientos `POSTED`.
  La reversión reutiliza las cuentas originales aunque estén inactivas, sin
  reactivarlas. Esta excepción pertenece al flujo interno de reversión:
  los movimientos normales y `publish_journal_entry()` siguen exigiendo cuentas
  activas; informar `reversal_of` por sí solo no habilita la excepción.

## Consultas contables

Las cuatro consultas se limitan a la Company de la URL y consideran únicamente
el historial contable válido: los asientos en `DRAFT` nunca aparecen ni afectan
los resultados.

Fechas: todos los rangos usan los parámetros opcionales `accounting_date_from` y
`accounting_date_to` en formato ISO (`YYYY-MM-DD`); sin ellos se considera todo
el historial. Un valor inválido responde `400 Bad Request`.

### Historial de asientos

`GET .../journal-entries/`

Devuelve los asientos de la Company en orden cronológico (`accounting_date`,
luego `number`). Admite además los filtros `status` (`DRAFT`, `POSTED` o
`REVERSED`; `DRAFT` siempre devuelve `[]`) y `source_type` (`MANUAL`,
`INVOICE`, `PAYMENT`, `IMPORT`).

```json
[
  {
    "id": 1,
    "number": 1,
    "accounting_date": "2026-01-10",
    "description": "Compra de insumos",
    "status": "POSTED",
    "source_type": "MANUAL",
    "source_id": null,
    "currency": "ARS",
    "created_by": null,
    "reversal_of": null,
    "metadata": null,
    "created_at": "2026-01-10T12:00:00+00:00",
    "updated_at": "2026-01-10T12:00:00+00:00"
  }
]
```

`GET .../journal-entries/<id>/`

Devuelve los mismos campos del asiento más sus movimientos. Un asiento borrador
o de otra Company responde `404`. Ejemplo abreviado:

```json
{
  "id": 1,
  "number": 1,
  "status": "POSTED",
  "lines": [
    {
      "id": 1,
      "account": 10,
      "account_code": "1.1.01",
      "account_name": "Caja",
      "description": "Compra de insumos",
      "debit": "100.00",
      "credit": "0.00"
    }
  ]
}
```

### Libro Diario

`GET .../reports/daily-journal/`

Consulta cronológica de los asientos del historial dentro del rango, con el
mismo formato del detalle: número, fecha contable, concepto y movimientos con
cuenta, Debe y Haber. Ejemplo abreviado:

```json
[
  {
    "number": 1,
    "accounting_date": "2026-01-10",
    "description": "Compra de insumos",
    "lines": [
      {"account_code": "1.1.01", "debit": "100.00", "credit": "0.00"},
      {"account_code": "5.1.01", "debit": "0.00", "credit": "100.00"}
    ]
  }
]
```

### Libro Mayor

`GET .../reports/general-ledger/<account_id>/`

Movimientos de una cuenta dentro del rango, en orden cronológico, con el saldo
acumulado de cada fila. El saldo se acumula sobre todo el historial: si el rango
comienza en una fecha posterior al primer movimiento, la primera fila parte del
saldo acumulado hasta ese momento. La cuenta debe pertenecer a la Company de la
URL (`404` en caso contrario).

```json
[
  {
    "accounting_date": "2026-02-10",
    "entry_number": 2,
    "description": "Venta de mercadería",
    "debit": "0.00",
    "credit": "60.00",
    "balance": "40.00"
  }
]
```

### Sumas y Saldos

`GET .../reports/trial-balance/`

Agrega los movimientos del rango por cuenta: sólo aparecen las cuentas con
movimientos y los resultados se calculan en cada petición, sin persistencia.

```json
[
  {
    "account": 10,
    "code": "1.1.01",
    "name": "Caja",
    "total_debit": "100.00",
    "total_credit": "60.00",
    "balance": "40.00"
  }
]
```

Los importes de todas las respuestas se serializan como cadena con dos
decimales y `balance` es `total_debit - total_credit`.

## Errores

Accounting expone cuatro códigos funcionales, registrados en
[ERROR_CODES.md](../ERROR_CODES.md), todos con HTTP `400`:

| Código | Situación |
| --- | --- |
| `NEX-ACC-001` | Código de cuenta duplicado dentro de la Company, al crear o actualizar. |
| `NEX-ACC-002` | Cambio prohibido de `code`, `name` o `account_type` de una cuenta con historial `POSTED` o `REVERSED`. |
| `NEX-ACC-003` | Publicación rechazada por las reglas contables del service. |
| `NEX-ACC-004` | Reversión rechazada por las reglas contables del service. |

En estos cuatro casos la API devuelve únicamente el código identificador y el
estado `400`; los motivos permanecen en el catálogo interno. Por ejemplo:

```json
{
  "code": "NEX-ACC-003"
}
```

Los demás errores de serializer y filtros conservan el formato estándar de DRF
y HTTP `400`. Los errores comunes siguen los mecanismos existentes: `401` sin
Bearer o con autenticación inválida, `403` sin membership, `404` recurso
inexistente o fuera de la Company autorizada y `405` método no permitido.
Sin Bearer se devuelve el `detail` nativo; un Bearer mal formado o inválido puede
devolver el código compartido `NEX-USR-010`. Los errores de perfil local de la
autenticación conservan los códigos y estados del módulo Users.

Una consulta válida sin registros devuelve `200` y una colección vacía. Una
reversión válida puede reutilizar cuentas originales inactivas: esa situación
no es un error. Los fallos internos inesperados no se convierten en estos códigos
funcionales.

## Pendiente / fuera de alcance actual

- Edición y eliminación de borradores y sus movimientos por API.
- Estados contables legales, balance general formal y estado de resultados.
- Cierres mensuales y anuales.
- Conciliación bancaria y reportes fiscales.
- Exportación a Excel/PDF e integración con Cloud.
- Paginación de los listados.

## Importación de asientos desde Excel

Los miembros autenticados de la compañía pueden descargar `GET /api/accounting/companies/{company_id}/journal-entries/template/` e importar con `POST /api/accounting/companies/{company_id}/journal-entries/import/`. Ambos requieren bearer token y pertenencia a la compañía.

`POST /api/accounting/companies/{company_id}/journal-entries/import/preview/` recibe únicamente `file` multipart y aplica el mismo lector y validaciones que la importación. Responde `200` con `{"lines": [{"account": 1, "description": "Caja", "debit": "100.00", "credit": "0.00"}]}`: los importes son cadenas decimales y `account` es el identificador de la cuenta de la compañía. Admite movimientos desbalanceados y no crea registros. Los errores son iguales a los de archivo y filas de la importación. El endpoint de importación existente sigue creando un borrador.

La plantilla contiene `Movimientos` con las columnas exactas `Código de cuenta`, `Descripción`, `Debe`, `Haber`, y `Plan de cuentas`, informativa, con las cuentas activas al descargar. Los códigos deben ingresarse como texto; los importes son ARS con hasta dos decimales. Cada línea requiere descripción y un único importe positivo; una celda de importe vacía equivale a cero. Se ignoran filas vacías. No se aceptan fórmulas, macros ni columnas adicionales. Máximos: 5 MB de archivo, 30 MB descomprimidos y 5000 filas de movimientos.

```bash
curl -X POST "$BASE/api/accounting/companies/$COMPANY/journal-entries/import/" \
  -H "Authorization: Bearer $TOKEN" \
  -F "accounting_date=2026-11-02" -F "description=Aporte inicial" \
  -F "file=@asiento.xlsx"
```

La respuesta `201` contiene el mismo detalle que el alta manual: `id`, `number`, `accounting_date`, `description`, `status` (`DRAFT`), `source_type` (`MANUAL`), `currency` (`ARS`) y `lines`, además de los demás campos del detalle. Los errores generales devuelven `400` con `file`; los errores por movimiento usan `{"rows": [{"row": 4, "fields": {"account": ["El código de cuenta no existe en la compañía."]}}]}`. Los errores de cabecera utilizan los campos del alta manual. No se guarda parcialmente una importación inválida.

El borrador puede consultarse en `GET /api/accounting/companies/{company_id}/journal-entries/drafts/{id}/` y publicarse con `POST /api/accounting/companies/{company_id}/journal-entries/{id}/publish/`. La publicación aplica las reglas habituales de balance; hasta entonces el borrador no integra los reportes históricos.

Billing crea automáticamente asientos publicados en ARS al emitir facturas
positivas, usando las cuentas configuradas en el perfil fiscal y la cotización
histórica persistida. Los detalles, redondeos, límites y ausencia de asientos
automáticos para notas de crédito están en [BILLING.md](BILLING.md) y
[API_FRANKFURTER.md](../API_FRANKFURTER.md). Accounting no consulta Frankfurter
ni registra monedas distintas de ARS.

## Pruebas

`apps/accounting/tests/` cubre cuentas, asientos manuales, borradores,
publicación, reversión, importación Excel, reportes y exportaciones CSV,
incluidos permisos y aislamiento por Company. Para ejecutar el módulo:

```sh
python manage.py test apps.accounting --settings=config.test_settings --noinput
```
