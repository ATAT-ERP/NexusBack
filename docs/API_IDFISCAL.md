# Integración con IDFiscal

## Servicio externo y alcance

[IDFiscal](https://idfiscal.com/cuit-argentina) ofrece información del padrón público de contribuyentes. Es un proveedor externo, no una integración directa ni afiliada a ARCA. Según el proveedor el padrón argentino se actualiza semanalmente, la denominación puede estar truncada a 30 caracteres y la condición de IVA es un resumen calculado. Los datos son referenciales y pueden estar incompletos o desactualizados. No reemplazan la confirmación del usuario.

La integración es opcional y no participa en el registro de compañías, emisión de facturas ni asientos. No crea registros. El domicilio no se devuelve porque la respuesta argentina documentada no lo incluye.

## Configuración

En el entorno del servidor, configure `IDFISCAL_ENABLED=true` e `IDFISCAL_API_KEY` con la clave generada en la cuenta del proveedor. La clave debe permanecer exclusivamente en el servidor. Por defecto la integración está deshabilitada; una clave ausente también la deja sin servicio, sin impedir el funcionamiento del backend. Para deshabilitarla, configure `IDFISCAL_ENABLED=false` y reinicie o recree el proceso con el entorno actualizado. No se usa la caché mientras esté deshabilitada.

## Endpoint

```http
GET /api/tax-lookup/?cuit=30-50001091-2
Authorization: Bearer <access_token>
```

Requiere autenticación Supabase y perfil activo, sin requerir compañía. Se admite un único parámetro `cuit`; se normalizan espacios, puntos y guiones y se exige un CUIT de 11 dígitos ASCII con dígito verificador válido antes de llamar al proveedor. Ejemplo ilustrativo:

```json
{"tax_id":"30500010912","legal_name":"BANCO DE LA NACION ARGENTINA","type":"organization","vat_condition":1}
```

`tax_id` y `legal_name` corresponden a Company. `type` mapea `HUMANA` a `individual` y `JURIDICA` a `organization`. `vat_condition` usa los códigos de Billing: `RESPONSABLE_INSCRIPTO` → 1, `EXENTO` → 4, `MONOTRIBUTO` → 6, `NO_ALCANZADO` → 15. Para `MONOTRIBUTO`, las categorías `AL`/`AV` se mapean a 13 y `AT`/`BT` a 16. `NO_INSCRIPTO` no equivale automáticamente a consumidor final y se devuelve `null`. Valores desconocidos y campos opcionales ausentes producen `null`; no se inventan datos. El CUIT devuelto por el proveedor debe coincidir con el solicitado y los campos usados deben tener tipos válidos.

El frontend debe permitir corregir o completar manualmente los valores, evitar consultas hasta que el CUIT sea válido y controlar respuestas tardías al cambiar el formulario. La razón social es una sugerencia y puede estar truncada. Un error no debe bloquear ningún formulario.

## Errores y límites

Entrada inválida o parámetros adicionales: `400`; CUIT no encontrado: `404`; límite local o del proveedor: `429`; integración deshabilitada, clave ausente o rechazada, timeout, conexión, JSON inválido o respuesta inesperada: `503`. Los errores no incluyen respuestas ni credenciales del proveedor. Una respuesta incompleta con CUIT coincidente y tipos correctos puede devolver `200` con campos `null`.

La [documentación oficial](https://idfiscal.com/docs), consultada el 11 de diciembre de 2026, indica para el plan gratis 30 consultas por minuto y 1.000 por día, compartidas por todos los países; publica planes de US$10/mes (120/minuto, 10.000/día) y US$25/mes (300/minuto, 50.000/día). Precios y condiciones pueden cambiar. El endpoint aplica preventivamente 25 solicitudes por minuto y 900 por día por proceso, incluidas consultas inválidas o servidas por caché. Son límites aproximados de DRF: no son atómicos ni coordinados entre procesos, instancias u otros consumidores de la misma clave, y no garantizan respetar la cuota del proveedor. IDFiscal puede responder 429 independientemente. No hay reintentos automáticos.

## Caché y llamada HTTP

Se usa la caché predeterminada de Django, local a cada proceso, por CUIT durante 24 horas. Sólo se guardan consultas exitosas válidas; no se almacenan datos en tablas. Cada worker tiene su propia caché y puede repetir llamadas; reinicios o desalojos pueden vaciarla antes del TTL. Las respuestas pueden permanecer desactualizadas durante ese tiempo.

Se consulta exclusivamente `https://idfiscal.com/v1/ar/cuit/{cuit}` por HTTPS, con el CUIT y la clave en `X-API-Key`. HTTPX tiene timeout de 3 segundos por operación de red, sin redirecciones ni proxies del entorno, y sin reintentos. El tiempo total puede superar 3 segundos al combinar fases de conexión y lectura. No se envía el token del usuario.

## Pruebas

Las pruebas `apps.company.tests.test_tax_lookup` simulan HTTP y no verifican el proveedor real. Para una prueba real, habilite la integración y configure la clave en el entorno del servidor, luego consulte dos veces el endpoint autenticado con un CUIT válido y mida cada solicitud desde el cliente; la primera puede usar caché preexistente y para medir una consulta sin caché debe reiniciarse el proceso apropiado. No registre la clave ni el Bearer. La consulta consume cuota; revise la vigencia y condiciones del proveedor antes de usarla.
