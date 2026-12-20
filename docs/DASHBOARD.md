# Consultas del dashboard

Ambas rutas requieren autenticación Bearer de Supabase. `company_id` es un UUID opcional. Sin él, se incluyen las empresas activas con membresía del usuario; con él, se incluye esa empresa si existe y el usuario es miembro, incluso si está inactiva, conforme a las consultas de lectura de los módulos existentes. Un UUID inválido responde 400 y una empresa inexistente o ajena responde 404. Los vencimientos son exclusivamente los propios del usuario, incluso en empresas compartidas.

La fecha de negocio utiliza `America/Argentina/Buenos_Aires`. Los límites de fechas son inclusivos. Los ejemplos tienen identificadores y datos ficticios.

## `GET /api/dashboard/summary/?company_id=<uuid>`

Sin `company_id`, `companies` contiene una fila por empresa activa accesible, ordenada por nombre e identificador. Con empresa especificada se devuelve `companies: []` y los totales corresponden a esa empresa. `active_companies` cuenta empresas activas del alcance; una consulta explícita de una inactiva devuelve cero en ese campo, aunque sus demás datos de lectura estén disponibles.

`pending` cuenta pendientes; `overdue` los pendientes anteriores a la fecha de negocio; `upcoming` los pendientes desde hoy hasta hoy más siete días. Los borradores de facturas y notas se cuentan por separado y juntos en `documents_draft`. `journal_entries_draft` sólo cuenta asientos DRAFT. La lista `upcoming_deadlines` incluye hasta cinco pendientes desde hoy en adelante, sin límite superior de fecha, ordenados por fecha e identificador. `recent_documents` contiene hasta cinco archivos, por creación e identificador descendentes. No se generan URLs firmadas.

Si una empresa no tiene perfil fiscal, su `billing_available` es `false` y sus tres conteos de facturación son `null`. Si alguna empresa del alcance carece de perfil, los totales globales de facturación también son `null`: no representan un total parcial. Las demás secciones siguen disponibles. Un alcance sin empresas devuelve listas vacías y conteos cero.

Ambos endpoints incluyen `billing_coverage`, con `companies_considered`, `companies_available` y `status`: `complete` si todas las empresas consideradas tienen perfil, `partial` si sólo algunas lo tienen, y `unavailable` si hay empresas pero ninguna tiene perfil. Un alcance vacío se considera `complete` con ambas cantidades en cero. La disponibilidad indica existencia de perfil fiscal, no que se hayan configurado todos los datos necesarios para emitir.

En el resumen, `billing_subtotal` contiene `invoices_draft`, `credit_notes_draft` y `documents_draft` de las empresas con perfil; es `null` si la cobertura es `unavailable`. Con cobertura `partial`, estos valores son un subtotal, mientras que los campos de Billing en `totals` siguen siendo `null`. Si no hay empresas, el subtotal es cero. La misma regla se aplica a un alcance empresarial.

Ejemplo global, con una empresa configurada:

```json
{
  "company_id": null,
  "business_date": "2026-01-01",
  "totals": {"active_companies": 1, "pending": 1, "overdue": 0, "upcoming": 1, "journal_entries_draft": 0, "billing_available": true, "invoices_draft": 1, "credit_notes_draft": 0, "documents_draft": 1},
  "billing_coverage": {"companies_considered": 1, "companies_available": 1, "status": "complete"},
  "billing_subtotal": {"invoices_draft": 1, "credit_notes_draft": 0, "documents_draft": 1},
  "companies": [{"id": "00000000-0000-4000-8000-000000000001", "name": "Ejemplo", "is_active": true, "pending": 1, "overdue": 0, "upcoming": 1, "journal_entries_draft": 0, "billing_available": true, "invoices_draft": 1, "credit_notes_draft": 0, "documents_draft": 1}],
  "upcoming_deadlines": [{"id": "00000000-0000-4000-8000-000000000002", "name": "Presentación", "due_date": "2026-01-05", "company_id": "00000000-0000-4000-8000-000000000001", "company__name": "Ejemplo", "status": "pending"}],
  "recent_documents": [{"id": "00000000-0000-4000-8000-000000000003", "name": "Archivo", "original_name": "archivo.pdf", "mime_type": "application/pdf", "created_at": "2025-12-31T12:00:00Z", "company_id": "00000000-0000-4000-8000-000000000001", "company__name": "Ejemplo"}]
}
```

## `GET /api/dashboard/analytics/?company_id=<uuid>`

`weekly_activity` contiene cuatro semanas de lunes a domingo, incluyendo la actual (`in_progress: true`). Cuenta facturas originalmente emitidas y notas `issued` por `issue_date`, y asientos `POSTED` por `accounting_date`. `documents_issued` suma sólo facturas y notas, no asientos. Cuando Billing no está disponible para alguna empresa del alcance, sus tres conteos semanales son `null`, no cero. Cada semana incluye `billing_subtotal` con esos mismos tres nombres para las empresas con perfil; es `null` con cobertura `unavailable`. Consultar `billing_coverage` antes de interpretar este subtotal.

`deadlines` corresponde al mes calendario actual. Las categorías son excluyentes: completados; pendientes con fecha anterior a hoy; pendientes entre hoy y hoy más siete días; y otros pendientes posteriores. Los campos `start` y `end` expresan el intervalo mensual completo.

`monthly_billing` es `null` en alcance global o si falta perfil fiscal. Para una empresa configurada contiene seis meses, incluido el actual, por cada moneda que tenga movimientos en ese intervalo; si no hay movimientos es `[]`. Los meses sin movimientos de una moneda representada contienen `"0.00"`. Los importes se expresan como cadenas decimales con impuestos, sin conversión: facturas originalmente emitidas menos notas `issued`, cada una en su propio mes de emisión. Son facturación ajustada, no cobros, ganancias, caja ni resultado contable.

Billing sólo permite acreditar una factura `issued`; al emitir la nota fija su número, fecha y el importe positivo de cada asociación. Cuando la suma de acreditaciones emitidas alcanza el total, cambia la factura a `cancelled`. Para las series, además de facturas `issued`, se incluyen facturas `cancelled` con número y fecha de emisión, total positivo y suma de asociaciones a notas emitidas con número y fecha igual al total de la factura. La suma se consulta sin multiplicar la factura por su número de notas. Una cancelación sin esa evidencia queda excluida. No se encontró otro flujo de cancelación en Billing. El modelo no registra un motivo de cancelación ni eventos históricos: si en el futuro se agregan otros flujos o existen datos alterados fuera de estas reglas, esa evidencia no prueba por sí sola la causa de la cancelación. Las series siguen siendo una fotografía del estado actual, no una reconstrucción temporal inmutable.

Ejemplo de empresa configurada sin movimientos:

```json
{
  "company_id": "00000000-0000-4000-8000-000000000001",
  "business_date": "2026-01-01",
  "timezone": "America/Argentina/Buenos_Aires",
  "billing_available": true,
  "billing_coverage": {"companies_considered": 1, "companies_available": 1, "status": "complete"},
  "weekly_activity": [
    {"start": "2025-12-08", "end": "2025-12-14", "in_progress": false, "invoices_issued": 0, "credit_notes_issued": 0, "documents_issued": 0, "billing_subtotal": {"invoices_issued": 0, "credit_notes_issued": 0, "documents_issued": 0}, "journal_entries_posted": 0},
    {"start": "2025-12-15", "end": "2025-12-21", "in_progress": false, "invoices_issued": 0, "credit_notes_issued": 0, "documents_issued": 0, "billing_subtotal": {"invoices_issued": 0, "credit_notes_issued": 0, "documents_issued": 0}, "journal_entries_posted": 0},
    {"start": "2025-12-22", "end": "2025-12-28", "in_progress": false, "invoices_issued": 0, "credit_notes_issued": 0, "documents_issued": 0, "billing_subtotal": {"invoices_issued": 0, "credit_notes_issued": 0, "documents_issued": 0}, "journal_entries_posted": 0},
    {"start": "2025-12-29", "end": "2026-01-04", "in_progress": true, "invoices_issued": 0, "credit_notes_issued": 0, "documents_issued": 0, "billing_subtotal": {"invoices_issued": 0, "credit_notes_issued": 0, "documents_issued": 0}, "journal_entries_posted": 0}
  ],
  "deadlines": {"start": "2026-01-01", "end": "2026-01-31", "completed": 0, "overdue": 0, "upcoming": 0, "other_pending": 0},
  "monthly_billing": []
}
```

Una fila mensual con movimientos tiene esta forma: `{"month":"2026-01-01","currency":"ARS","invoices_total":"100.00","credit_notes_total":"20.00","adjusted_total":"80.00"}`. La primera fecha identifica el mes.
