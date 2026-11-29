# Integración con Frankfurter

## Servicio externo

[Frankfurter](https://frankfurter.dev/) es una API pública de cotizaciones de
referencia. NexusBack usa la API **v2**, cuya base es
`https://api.frankfurter.dev/v2`. La consulta concreta está fijada en el
backend; no se configura una URL por solicitud. Las fuentes publican tasas una
o varias veces al día, por lo que no deben tratarse como precios de mercado en
tiempo real.

La instancia pública no requiere API key ni autenticación. Su documentación
actual informa que no tiene cuotas diarias o mensuales, aunque las solicitudes
se limitan para prevenir abuso. No ofrece SLA ni garantía de disponibilidad.
Es gratuita para uso comercial. Las cotizaciones pueden faltar, llegar tarde o
revisarse; son referenciales y no constituyen por sí mismas una tasa oficial
fiscal, contable o legal. Los datos agregados por Frankfurter y los datos de
cada proveedor pueden estar sujetos a condiciones distintas. Consulte la
[licencia y condiciones de datos](https://frankfurter.dev/license/) y los
[términos oficiales](https://frankfurter.dev/).

Estas condiciones se verificaron en la documentación oficial el 29 de
noviembre de 2026. Pueden cambiar; la API se trata como una dependencia externa
que puede no estar disponible.

## Integración en NexusBack

| Responsabilidad | Ubicación |
| --- | --- |
| Servicio, monedas, consulta HTTP y caché | `apps/billing/services/exchange_rates.py` |
| Vista y validación de query string | `apps/billing/views/exchange_rate.py` |
| Ruta bajo Billing | `apps/billing/urls.py` |
| Incorporación bajo `/api/` | `config/urls.py` |
| Pruebas del proveedor y endpoint | `apps/billing/tests/test_exchange_rates.py` |

Flujo de una solicitud:

1. El cliente realiza una solicitud autenticada a NexusBack con un único
   parámetro `currency`.
2. La vista valida que la moneda sea una de las admitidas.
3. El servicio devuelve la entrada de caché si está vigente.
4. Si no hay entrada, consulta el par moneda/ARS en Frankfurter. Para ARS no
   llama al proveedor.
5. Comprueba el par informado, que la cotización sea numérica, finita y mayor
   que cero, y que la fecha tenga formato ISO y sea válida.
6. Normaliza el resultado en moneda, destino, cotización decimal, fecha,
   fuente e indicador referencial; almacena en caché sólo resultados válidos.
7. La vista serializa `rate` como cadena decimal y `date` como `YYYY-MM-DD`.

No se envían a Frankfurter datos personales, empresariales, contables ni el
token del usuario. La consulta contiene sólo el par de monedas.

## Endpoint de NexusBack

```http
GET /api/billing/exchange-rates/?currency=USD
Authorization: Bearer <access_token>
```

Requiere un Bearer de Supabase válido y un perfil local activo. Se admite
exactamente un parámetro `currency`, una sola vez y en mayúsculas:

| Valor | Destino | Origen |
| --- | --- | --- |
| `ARS` | `ARS` | `INTERNAL` |
| `USD` | `ARS` | `FRANKFURTER` |
| `EUR` | `ARS` | `FRANKFURTER` |
| `BRL` | `ARS` | `FRANKFURTER` |

`rate` expresa pesos argentinos por una unidad de la moneda consultada. Para
ARS el valor es `1` y la fecha corresponde a la fecha local de Django. Para
las monedas extranjeras se conserva la precisión decimal devuelta; no se
redondea aquí a centavos.

Ejemplo ilustrativo, no es una cotización actual:

```json
{
  "currency": "USD",
  "target_currency": "ARS",
  "rate": "1500.250000",
  "date": "2026-11-27",
  "source": "FRANKFURTER",
  "reference": true
}
```

| Campo | Significado |
| --- | --- |
| `currency` | Moneda de origen solicitada. |
| `target_currency` | Moneda destino, siempre `ARS`. |
| `rate` | Pesos argentinos por unidad de origen, como cadena decimal. |
| `date` | Fecha reportada por el proveedor; para ARS, fecha local de Django. |
| `source` | `FRANKFURTER` para cotización externa o `INTERNAL` para ARS. |
| `reference` | Siempre `true`; indica carácter referencial. |

Una moneda ausente, desconocida, en minúsculas, parámetros adicionales o un
parámetro duplicado producen `400 Bad Request`. El cuerpo de validación usa el
formato DRF y el detalle del campo `currency`. Sin autenticación la API devuelve
`401 Unauthorized` (o el error compartido correspondiente si el Bearer está
mal formado o no es válido). Una falla HTTP, de conexión, timeout, TLS, JSON,
par de monedas, fecha o valor del proveedor produce `503 Service Unavailable`:

```json
{"detail": "La cotización no está disponible temporalmente."}
```

Por ejemplo, parámetros adicionales producen `400`:

```json
{"currency": ["Indique únicamente una moneda."]}
```

Un Bearer mal formado o rechazado devuelve el error compartido de autenticación,
por ejemplo:

```json
{"code": "NEX-USR-010", "message": "No fue posible autenticar la solicitud."}
```

No se sustituye una cotización fallida por una anterior ni por un valor
estimado. ARS devuelve `200 OK` sin solicitud externa.

## Caché

Se usa la caché estándar de Django con clave
`exchange-rate:frankfurter:<currency>:ARS` y TTL de 3600 segundos. La caché
predeterminada del proyecto es local al proceso: los usuarios servidos por el
mismo proceso la comparten, pero no hay coordinación garantizada entre workers,
procesos o instancias. Al vencer la entrada se consulta nuevamente. Los errores
y respuestas inválidas no se almacenan. ARS no necesita caché ni consulta
externa.

## Controles de la llamada

El servicio usa HTTPS y un destino fijo, establece timeout de 5 segundos,
desactiva redirecciones y no confía en proxies heredados del entorno
(`trust_env=False`). Usa `Accept: application/json`. No hay URL de destino
controlada por el cliente. El cliente HTTP valida TLS con su configuración
predeterminada; no hay una opción de desactivar la validación en este código.
La respuesta se valida antes de ser devuelta o guardada.

## Relación con Billing y Accounting

Este endpoint sólo obtiene una cotización referencial. La creación y emisión de
facturas no dependen de Frankfurter: Billing permite guardar una cotización
manual y persiste moneda, tasa, fecha y origen en el comprobante. Esos valores
históricos se congelan al emitir; un comprobante no se recalcula con una
cotización actual. Para Accounting, Billing usa la tasa guardada para convertir
importes positivos a ARS y aplicar sus reglas de precisión y redondeo. Accounting
sigue operando únicamente en ARS. La contabilización automática de notas de
crédito no está implementada.

Las reglas completas están en [Billing](modules/BILLING.md) y
[Accounting](modules/ACCOUNTING.md).

## Pruebas

`apps/billing/tests/test_exchange_rates.py` simula `httpx.get`; no contacta al
proveedor real. Comprueba monedas, caché, parámetros HTTP, validación de
respuesta, errores, autenticación y respuesta de la API. Para ejecutarla con la
configuración de pruebas del repositorio:

```sh
python manage.py test apps.billing.tests.test_exchange_rates --settings=config.test_settings --noinput
```

Una ejecución de esa prueba no verifica disponibilidad ni valores actuales de
Frankfurter.
