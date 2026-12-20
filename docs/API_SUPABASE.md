# Integración con Supabase

## Servicios utilizados

NexusBack integra tres partes del proyecto Supabase con funciones distintas:

| Componente | Uso en A.T.A.T. | Integración del backend |
| --- | --- | --- |
| Auth | Registro, login, sesión y validación de identidad. | `apps/users/authentication.py` y vistas de `apps/users/api/`. |
| Storage | Archivos privados de Cloud y PDFs de Billing. | `apps/cloud/files/storage.py`, servicios de Cloud y `apps/billing/services/representation.py`. |
| PostgreSQL | Base relacional de NexusBack. | Django ORM y `psycopg`; conexión por configuración PostgreSQL, no por el cliente Supabase Python. |

No se encontró uso backend de Realtime, Edge Functions, Supabase Functions,
Vault ni Database REST. La dependencia `supabase>=2.34.1,<3.0` proporciona los
clientes Python de Auth y Storage. `httpx` se usa además para operaciones
directas de Auth. Auth y Storage usan el URL del proyecto; Django se conecta a
PostgreSQL con sus variables `POSTGRES_*` y `DB_PASSWORD`.

El backend ofrece a PortalWeb y mobile contratos HTTP propios bajo `/api/`.
Los clientes se autentican con Supabase Auth y envían el access token como
`Authorization: Bearer <access_token>`; NexusBack lo valida y aplica después
los perfiles, roles y membresías locales. Las credenciales privilegiadas de
servidor no deben distribuirse a los clientes.

Referencias oficiales: [Supabase Auth](https://supabase.com/docs/guides/auth),
[JWT](https://supabase.com/docs/guides/auth/jwts),
[Storage](https://supabase.com/docs/guides/storage) y
[Python SDK](https://supabase.com/docs/reference/python/introduction).

## Supabase Authentication

### Responsabilidades y contratos internos

Supabase mantiene las credenciales de autenticación, verifica correo según la
configuración externa, gestiona las sesiones y emite access y refresh tokens.
NexusBack no guarda contraseñas. El módulo `users` solicita registro y login a
Supabase Auth, devuelve los tokens de sesión al cliente y crea o recupera un
perfil local `User` usando el UUID y el correo devueltos por Supabase. No usa
metadata enviada por el cliente para crear el perfil ni asigna privilegios
administrativos automáticamente.

| Ruta | Propósito | Acceso |
| --- | --- | --- |
| `POST /api/users/register/` | Registro tradicional con email y contraseña; crea perfil local desde la identidad devuelta por Auth. | Público |
| `POST /api/users/login/` | Login con email y contraseña; sincroniza si falta el perfil local. | Público |
| `POST /api/users/login/google/nonce/` | Emite un nonce para un intento Google. | Público |
| `POST /api/users/login/google/` | Intercambia ID token Google y nonce por sesión Supabase. | Público |
| `POST /api/users/logout/` | Cierra en Supabase la sesión local representada por el access token. | Bearer |
| `POST /api/users/password/change/` | Verifica contraseña actual y cambia la contraseña en Auth. | Bearer |
| Otros endpoints protegidos de `users` y los demás módulos | Aceptan access token vigente. | Bearer |

El login devuelve `access_token`, `refresh_token`, `token_type`, `expires_in`
y datos del perfil local. El backend no expone un endpoint propio de refresh:
el cliente utiliza el SDK de Supabase para renovar y almacenar la sesión. El
logout solicita `scope=local`; un access JWT puede continuar válido hasta su
expiración, por lo que el cliente descarta ambos tokens al recibir `204`.

Los usuarios autenticados se identifican localmente por el UUID (`sub`) de
Supabase Auth. Al procesar un Bearer, NexusBack recupera el usuario remoto
verificado y crea un perfil mínimo si no existe. Si el correo ya pertenece a
otro UUID local, rechaza la identidad y no enlaza perfiles. Los perfiles nuevos
usan defaults locales: activos y sin privilegios de administrador. Que Auth
autentique a una identidad no le concede acceso a empresas: los roles globales
y las membresías de `Company` se administran localmente. Véanse
[Users](modules/USERS.md) y [Company](modules/COMPANY.md).

### Validación del JWT en NexusBack

`SupabaseBearerAuthentication` (`apps/users/authentication.py`) requiere un
header Bearer con un solo token. Ejecuta `supabase.auth.get_user(token)` para
obtener la identidad actual desde el servicio Auth y `get_claims(token)` para
validar el JWT y obtener claims verificados. El mínimo declarado en
`requirements.txt` es `supabase>=2.34.1,<3.0`, que incluye la API `get_claims`.

El SDK valida vencimiento y firma. Para claves asimétricas, `get_claims` usa el
JWKS de Auth, que puede quedar en caché por el SDK. Para claves simétricas,
delegar la validación al endpoint Auth es necesario; `get_user` siempre consulta
el servicio para confirmar el usuario actual. NexusBack no descarga ni
administra una clave de firma propia.

Además, el backend comprueba explícitamente que:

- `iss` sea `<SUPABASE_URL>/auth/v1`;
- `aud` y `role` sean `authenticated`;
- `is_anonymous` sea exactamente `false`;
- el `sub` sea un UUID y coincida con el ID de usuario devuelto por `get_user`;
- el objeto de usuario devuelto tenga audiencia y rol `authenticated` y no sea anónimo.

Estas comprobaciones rechazan tokens anónimos, credenciales de servicio y
tokens destinados a otro emisor o audiencia. La firma y expiración se delegan
al SDK/Auth como se describió; NexusBack no vuelve a implementarlas. Luego
sincroniza el perfil y exige `User.is_active`. Roles de autorización de negocio,
permisos administrativos y membership son controles locales posteriores.

### Inicio de sesión con Google

El cliente solicita `POST /api/users/login/google/nonce/` (cuerpo vacío). La
respuesta es `{"nonce":"<valor>","expires_in":300}`. Conserva el valor original
sólo durante el intento y calcula su SHA-256 sobre UTF-8 en hexadecimal minúsculo.
PortalWeb pasa el hash a `google.accounts.id.initialize({client_id, nonce})`;
Android usa Credential Manager con `GetGoogleIdOption.Builder().setServerClientId(webClientId).setNonce(hash)`.
Google devuelve un ID token que incluye el hash. El cliente envía por HTTPS:

```json
{"id_token":"<google_id_token>","nonce":"<nonce_original>"}
```

a `POST /api/users/login/google/`. Supabase verifica firma, audiencia, expiración
y la correspondencia del nonce con el hash del ID token. NexusBack consume el
nonce antes de contactar a Supabase, incluso si falla el intento; para reintentar
se necesita un nonce y un ID token nuevos. PostgreSQL guarda sólo el hash y lo
consume atómicamente, con vencimiento a los cinco minutos. Los nonces vencidos
se eliminan al emitir otro. No registrar credenciales ni nonce en clientes o proxies.
La respuesta `200` es idéntica al login tradicional:

```json
{"id":"<uuid>","access_token":"<supabase_access_token>","refresh_token":"<supabase_refresh_token>","expires_in":3600,"token_type":"bearer"}
```

NexusBack valida el access token de Supabase y el perfil local existente, o crea
el perfil mínimo conforme a la política vigente. Un conflicto de email con otro
UUID no vincula cuentas; perfiles inactivos se rechazan. La vinculación de
identidades es responsabilidad de Supabase Auth y su configuración, no de la
coincidencia de email en NexusBack. Los permisos y membresías siguen siendo
locales. No se devuelve ningún token del proveedor Google.

Errores: `400 NEX-USR-003` por entrada inválida; `401 NEX-USR-010` por nonce
ausente del almacén, vencido, usado o credencial rechazada; `403 NEX-USR-001/002`
por conflicto o perfil inactivo; `429 NEX-USR-007` por límite de Supabase;
`502 NEX-USR-009` por fallo del intercambio; `NEX-USR-012` ante error de base
al validar el perfil. Si falta un campo, la validación responde `400`. El token
Supabase se valida mediante el mismo mecanismo Bearer que las demás rutas.

Antes de habilitar el flujo, verificar en Google Cloud la pantalla de
consentimiento y crear credenciales OAuth Web y Android (package y huellas
SHA-1 de cada firma, incluidas pruebas y producción). Android solicita el
ID token usando el **Web client ID** como server client ID. Configurar en el
proveedor Google de Supabase los IDs OAuth autorizados según los clientes
utilizados, el secret Web y mantener activa la verificación de nonce; confirmar
que el `aud` real de cada ID token esté entre los IDs autorizados. Para flujos
con redirección también registrar el callback exacto indicado por Supabase.
Los IDs reales, configuración del proveedor y estado de vinculación no son
visibles en este repositorio y deben verificarse externamente. No se requieren
variables nuevas en NexusBack. Los secretos permanecen en servidor/Supabase.
No se solicitan permisos de Google Calendar.

La integración de PortalWeb y Android y una prueba real con Google y Supabase
quedan pendientes. Referencia: [Google Sign-In en Supabase](https://supabase.com/docs/guides/auth/social-sign-in/auth-google).

## Supabase Storage

### Uso y organización

El bucket encontrado en el código es `documents`, utilizado para documentos de
Cloud y representaciones PDF de Billing. El cliente está en
`apps/cloud/files/storage.py` y se crea con `SUPABASE_URL` y
`SUPABASE_SECRET_KEY`; las operaciones usan el SDK Python de Storage. No se
encontraron otros buckets en el código. La existencia, privacidad, políticas,
límites remotos y configuración efectiva del bucket deben verificarse en el
Dashboard: el repositorio no las puede demostrar.

La clave física tiene forma `<company_uuid>/<document_uuid>`. La tabla Django
`documents` guarda Company, nombre visible y original, `storage_key`, MIME,
tamaño, categoría y timestamps. El `storage_key` no se expone en API. Cambiar
`name` sólo modifica metadata, no renombra el objeto físico.

### Operaciones y autorización

| Operación | Comportamiento |
| --- | --- |
| Subida | `POST /api/cloud/files/` recibe multipart; valida y carga a Storage antes de crear metadata. Si falla la escritura de metadata, intenta borrar el objeto como compensación. |
| Descarga | `GET /api/cloud/files/{id}/download/?company_id=...` verifica membresía sobre la Company real del archivo y devuelve `url`, URL firmada de 60 segundos. |
| Lectura XLSX | `GET /api/cloud/files/{id}/sheets/?company_id=...` y `.../sheets/{sheet}/?company_id=...` descargan contenido desde Storage después de validar extensión y membresía. |
| Edición | `PATCH /api/cloud/files/{id}/?company_id=...` sólo cambia metadata `name` y `category_id`; la Company debe estar activa. |
| Eliminación | No hay acción HTTP de eliminación ni borrado ordinario del objeto. |

Para operaciones con documentos se exige Bearer y membresía `CompanyMember`.
La carga y edición requieren Company activa. El listado, consulta de uso,
descarga y lectura XLSX se permiten a miembros incluso si la Company está
inactiva. Los enlaces firmados son portadores temporales; cualquier persona que
los obtenga puede usarlos hasta vencer, por lo que el cliente no debe
registrarlos ni compartirlos sin necesidad. El backend comprueba membresía al
generarlos, pero no controla una URL ya emitida durante sus 60 segundos.

El serializer admite archivos no vacíos de hasta 6 MiB y MIME declarado PDF,
JPEG, PNG, DOCX o XLSX. El MIME declarado no se contrasta con el contenido real.
`DOCUMENT_COMPANY_LIMIT_MB` (12 MiB por defecto) se muestra como cuota en el
endpoint de uso, pero la carga no compara el nuevo archivo con esa cuota. La
variable `DOCUMENT_STORAGE_SAFE_LIMIT_MB` (40 MiB por defecto) se lee en
settings pero no se utiliza en la lógica observada. Son limitaciones de la
implementación local; no describen límites del plan contratado en Supabase.

Billing genera el PDF de una factura o nota de crédito ya emitida, registra su
metadata mediante Cloud y guarda una referencia `representation_file` en el
comprobante. Una sola representación se reutiliza; emisión y PDF son procesos
independientes. El documento
[BILLING_REPRESENTATION.md](modules/BILLING_REPRESENTATION.md) detalla el
contrato, errores y reintentos.

Los fallos de Storage se traducen a `NEX-DOC-003` al subir, `NEX-DOC-004` al
crear URL firmada y `NEX-DOC-005` al descargar para leer XLSX; responden `502`.
Si falla la base luego de una subida, Cloud intenta compensarla. No hay
eliminación física expuesta ni una garantía transaccional distribuida entre
PostgreSQL y Storage.

Véase [Cloud](modules/CLOUD.md) para contratos completos de archivos y
[Códigos de error](ERROR_CODES.md) para respuestas públicas.

## Configuración del servidor

Las variables se cargan desde el entorno; en desarrollo Django también lee
`.env` en la raíz. `.env.example` contiene nombres vacíos y valores locales,
nunca debe reemplazarse por credenciales reales en documentación.

| Variable | Finalidad / consumidor | Requerida | Sensible |
| --- | --- | --- | --- |
| `SUPABASE_URL` | URL del proyecto; Auth y Storage. | Sí | No es una credencial, pero identifica el proyecto. |
| `SUPABASE_KEY` | Clave publicable/anon para crear cliente de Auth del backend. | Sí | No es secreta; puede ser pública con RLS y controles adecuados. |
| `SUPABASE_SECRET_KEY` | Credencial de servidor para el cliente de Storage. | Sí | **Sí**, exclusiva del backend; nunca PortalWeb o mobile. |
| `POSTGRES_DB`, `POSTGRES_USER`, `DB_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT` | Conexión Django/psycopg a PostgreSQL/Supabase. | Sí | `DB_PASSWORD` sí; usuario y host son datos de infraestructura. |
| `DJANGO_SECRET_KEY` | Firma y seguridad de Django. | Sí | **Sí**, exclusiva del servidor. |
| `DJANGO_DEBUG` | Activa/desactiva modo debug. | No; default de settings | No; en producción debe ser `False`. |
| `DJANGO_ALLOWED_HOSTS` | Hosts HTTP aceptados por Django. | No; default local sólo con debug | No. |
| `CORS_ALLOWED_ORIGINS` | Orígenes de navegador autorizados. | No; defaults locales sólo con debug | No. |
| `CSRF_TRUSTED_ORIGINS` | Orígenes confiables para solicitudes que usan CSRF. | No | No. |
| `DJANGO_TRUST_PROXY_HEADERS` | Confiar en headers del proxy de producción. | No | Ajustar sólo tras proxy confiable. |
| `DJANGO_SECURE_HSTS_SECONDS` | Duración de HSTS; default 0 en debug y 3600 en producción. | No | No. |
| `DOCUMENT_MAX_SIZE_MB` | Máximo por archivo; default 6. | No | No. |
| `DOCUMENT_COMPANY_LIMIT_MB` | Valor de cuota que devuelve Cloud; default 12. | No | No. |
| `DOCUMENT_STORAGE_SAFE_LIMIT_MB` | Configurada en settings; default 40, actualmente sin consumidor funcional encontrado. | No | No. |

En todos los entornos, estas variables se configuran como secretos/variables
del servicio backend. Los clientes públicos reciben únicamente la URL y clave
publicable que sus propios SDK necesiten; no reciben claves secretas, service
role keys, contraseñas de base, tokens de usuario ajenos ni el secret de Google.

## Pruebas y límites de verificación

Las pruebas de `apps/users/tests/test_authentication.py` cubren registro/login
simulados, sincronización de perfil, usuarios inactivos y conflicto de email.
`VerifiedClaimsAPITests` usa JWT firmados de prueba; simula la obtención de JWKS
del SDK y comprueba firmas RSA, claims alterados, issuer, audience, subject,
rol, anonimato y vencimiento. También prueba la delegación de tokens simétricos
a Supabase Auth. No realiza login real ni verifica configuración del proyecto
Supabase.

Las pruebas de `apps/cloud/files/tests/` y `apps/cloud/excel/tests/` simulan
Storage para subida, URL firmada, descarga, metadatos, permisos, cuota
reportada y lectura de hojas. Las pruebas de representaciones Billing también
simulan almacenamiento. No prueban el bucket, las políticas remotas, su
privacidad efectiva, límites de plan ni OAuth real. Esas comprobaciones requieren
un entorno externo autorizado y configuración vigente.
