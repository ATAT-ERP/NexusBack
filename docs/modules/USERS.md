# Módulo `users`

## Finalidad

`users` representa el perfil local de los usuarios del ERP. La autenticación
pertenece a Supabase Auth y el perfil de aplicación se almacena en
`public.users`.

El identificador es un UUID pensado para coincidir con el UUID de Supabase
Auth. Actualmente no existe una clave foránea física entre `public.users` y
`auth.users`.

Supabase Auth es la fuente de verdad de identidad y autenticación.
`public.users.email` es una copia operativa para consultas del ERP. Los nuevos
registros guardan el mismo email usado en Supabase Auth; los usuarios históricos
pueden conservar temporalmente `email = null`.

## Modelo actual

La tabla física es `public.users` y contiene los siguientes campos:

| Campo | Descripción |
| --- | --- |
| `id` | UUID y clave primaria del perfil. |
| `email` | Copia operativa del email; puede ser `null` en usuarios históricos. |
| `first_name` | Nombre; puede comenzar vacío. |
| `last_name` | Apellido; puede comenzar vacío. |
| `avatar_path` | Ruta del avatar opcional. |
| `is_active` | Estado local del usuario. |
| `is_system_admin` | Administración global del sistema, no un rol por empresa. |

## Estructura actual

```text
apps/users/
├── api/
│   ├── __init__.py
│   ├── serializers.py
│   ├── views.py
│   └── urls.py
├── migrations/
├── authentication.py
├── apps.py
└── models.py
```

## Flujo actual

```text
/api/users/
      ↓
DRF Router
      ↓
UserViewSet
      ↓
UserSerializer
      ↓
User / Django ORM
      ↓
public.users
```

Las operaciones CRUD estándar se resuelven principalmente mediante mixins de
DRF y el ORM de Django, evitando wrappers innecesarios en el modelo.

El registro sigue este flujo:

```text
Portal / Mobile
      ↓
NexusBack
      ↓
Supabase Auth
      ↓
identidad + UUID
      ↓
public.users (perfil local mínimo)
```

El login sigue este flujo:

```text
Portal / Mobile
      ↓
POST /api/users/login/
      ↓
NexusBack
      ↓
Supabase Auth
      ↓
sesión + identidad verificada
      ↓
sincronización del perfil local por UUID
      ↓
validación de perfil activo
      ↓
tokens al cliente
```

## Endpoints actuales

```text
GET    /api/users/
GET    /api/users/search/?q=valor
GET    /api/users/me/
PATCH  /api/users/me/
POST   /api/users/register/
POST   /api/users/login/
POST   /api/users/logout/
POST   /api/users/password/change/

GET    /api/users/<uuid>/
PUT    /api/users/<uuid>/
PATCH  /api/users/<uuid>/
POST   /api/users/<uuid>/system-admin/
POST   /api/users/<uuid>/activate/
POST   /api/users/<uuid>/deactivate/
```

`DELETE` no está implementado actualmente.

La creación directa de perfiles mediante `POST /api/users/` no está disponible.
El registro normal usa `POST /api/users/register/`; las identidades creadas
directamente en Supabase Auth se sincronizan tras autenticar un token o iniciar
sesión. El perfil propio se consulta con `GET /api/users/me/` y se actualiza con
`PATCH /api/users/me/`;
la identidad se obtiene del Bearer y no de un UUID enviado por el cliente. Sólo
se pueden modificar `first_name` y `last_name`. Las escrituras rechazan `id`,
`email`, `avatar_path`, `is_active`, `is_system_admin` y cualquier otro campo.
Los campos personales omitidos en un PATCH conservan su valor. Los endpoints
por UUID existentes se mantienen para compatibilidad y administración; un
usuario normal sólo accede a su propio UUID. Un futuro cambio de email deberá
actualizar primero Supabase Auth y luego `public.users`.

La búsqueda consulta únicamente `public.users` por nombre, apellido o email,
sin distinguir mayúsculas y minúsculas.

### Contrato del perfil propio

`GET /api/users/me/` responde con `id`, `email`, `first_name`, `last_name`,
`avatar_path`, `is_active` e `is_system_admin`. `PATCH /api/users/me/` acepta,
por ejemplo, `{"first_name":"Ana","last_name":"Pérez"}` y devuelve el
perfil actualizado con el mismo serializer. Los campos de perfil que no se
incluyen en el PATCH conservan sus valores.

Un dato inválido o un campo protegido devuelve `400 Bad Request` con el formato
`{"code":"NEX-USR-003","message":"Los datos enviados no son válidos.","errors":{...}}`.
La falta de Bearer devuelve `401`; la falta de permisos o un perfil inactivo
devuelve `403`.

## Operaciones administrativas

Estas rutas requieren un Bearer válido cuyo perfil local tenga
`is_system_admin = True`:

- `POST /api/users/<uuid>/system-admin/` recibe
  `{"is_system_admin": true|false}` y cambia ese privilegio en otro usuario.
- `POST /api/users/<uuid>/activate/` activa el perfil local objetivo.
- `POST /api/users/<uuid>/deactivate/` desactiva el perfil local objetivo.

Un administrador no puede desactivarse ni quitarse su propio privilegio. Estas
operaciones no eliminan perfiles locales ni usuarios de Supabase Auth.

## Errores

Los códigos aplicables al módulo incluyen `NEX-USR-003` para datos inválidos,
`NEX-USR-004` para un usuario inexistente, `NEX-USR-005` para una cuenta no
creada por Supabase Auth, `NEX-USR-006` para un perfil local no creado,
`NEX-USR-007` para rate limit, `NEX-USR-008` para credenciales inválidas y
`NEX-USR-009` para un fallo de login. `NEX-USR-010` representa un encabezado
mal formado o un Bearer inválido; sin encabezado, DRF responde `401` con `detail`.
`NEX-USR-011` representa una falta de permisos y
`NEX-USR-012` un fallo interno al validar el perfil local autenticado.
`NEX-USR-013` representa un fallo de Supabase al cerrar una sesión y
`NEX-USR-014` un fallo de Supabase al actualizar la contraseña. La fuente de
verdad del catálogo es [docs/ERROR_CODES.md](../ERROR_CODES.md).

## Estado de autenticación

- `POST /api/users/register/` y `POST /api/users/login/` son públicos.
- `POST /api/users/logout/` requiere Bearer y cierra con scope local la sesión
  de Supabase representada por ese token; responde `204 No Content`.
- `POST /api/users/password/change/` requiere Bearer y recibe
  `current_password`, `new_password` y `confirm_password`. Sólo actualiza la
  contraseña de la identidad autenticada en Supabase Auth; no modifica
  `public.users` y responde `204 No Content`.
- El access JWT emitido puede seguir siendo válido hasta su expiración después
  del logout. El cliente debe descartar sus access y refresh tokens tras el 204.
- Los demás endpoints de `users` requieren `Authorization: Bearer <access_token>`.
- NexusBack valida el Bearer ante Supabase Auth y crea un perfil local mínimo
  cuando la identidad verificada todavía no tiene uno. La sincronización usa el
  UUID y email devueltos por Supabase, no metadata del cliente, y no concede
  privilegios administrativos. Si el email ya pertenece a otro UUID local, la
  identidad se rechaza sin vincular perfiles.
- El login sincroniza perfiles ausentes a partir de la identidad devuelta por
  Supabase Auth. El registro crea el perfil desde la respuesta de Supabase.
  Los perfiles nuevos usan los defaults del modelo: activos y sin privilegios
  de administrador.
- Si Supabase crea una cuenta pero falla la creación del perfil local, el
  registro responde con un error interno; la cuenta remota no se revierte.
- Un perfil con `is_active = False` no puede iniciar sesión ni operar con un
  Bearer válido. Un usuario inactivo no puede reactivarse a sí mismo.
- Un usuario normal sólo puede consultar y editar su propio perfil.
- Un administrador global puede listar, buscar, consultar y editar cualquier
  perfil. El listado y la búsqueda son administrativos y no están disponibles
  para incorporar colaboradores; Company mantiene esa operación por correo.
  También puede activar, desactivar y cambiar `is_system_admin` de otros
  usuarios mediante las acciones administrativas explícitas.
- Un administrador no puede desactivarse ni quitarse su propio privilegio.
- Supabase PostgreSQL está conectado y la migración inicial está aplicada.
- El registro email/password mediante Supabase Auth está implementado.
- El login email/password mediante Supabase Auth está implementado.
- El cambio autogestionado de contraseña mediante Supabase Auth está implementado.
- La confirmación de email está desactivada en la configuración actual del proyecto.
- Refresh todavía no está implementado.
- El Bearer de una sesión OAuth de Supabase utiliza el mismo circuito; la habilitación externa de Google y los clientes están pendientes.

Si Supabase Auth crea la cuenta pero falla la creación de `public.users`, el
backend responde el error de perfil local. No se revierte la cuenta remota:
la operación `sign_up` usa una clave publishable o anon y no puede eliminarla
de forma segura sin añadir privilegios administrativos.


## Google mediante Supabase: integración futura

PortalWeb y Android usan el navegador y Supabase Auth para OAuth. Supabase
recibe el callback de Google y entrega su propia sesión al cliente; NexusBack
recibe exclusivamente `Authorization: Bearer <access_token>` de Supabase. No
se envía el token de Google ni el refresh token a NexusBack. El cliente conserva
y renueva la sesión mediante el SDK de Supabase; NexusBack no expone refresh.
Recomendamos PKCE y el procesamiento de callback del SDK correspondiente.

La primera solicitud protegida consulta la identidad al servidor Auth configurado,
y crea el perfil por UUID si falta. Sólo se copia el email; nombre y apellido
comienzan vacíos y pueden completarse con `PATCH /api/users/me/`. No hay un
estado obligatorio de registro pendiente. Un email ya usado por otro UUID causa
403, sin vincular cuentas. El mismo UUID conserva el perfil, sus permisos y
membresías. No se importan roles ni metadatos personales de OAuth. Un perfil
nuevo no es administrador y no tiene empresas automáticamente. Un usuario
inactivo recibe 403. `GET /api/companies/` lista las empresas permitidas;
los endpoints de empresas y módulos aplican sus permisos habituales. Consultar
[Company](COMPANY.md) para membresías y roles.

Ejemplo orientativo para Vue con supabase-js (configurar el cliente con URL y
clave pública del proyecto, y una URL de retorno registrada):

```js
const { error } = await supabase.auth.signInWithOAuth({
  provider: 'google',
  options: { redirectTo: redirectUrl },
})
// Tras el callback procesado por el SDK:
const { data: { session } } = await supabase.auth.getSession()
const response = await fetch(`${apiUrl}/api/users/me/`, {
  headers: { Authorization: `Bearer ${session.access_token}` },
})
```

Ejemplo orientativo para Android con supabase-kt y Auth configurado para el
deep link o App Link elegido:

```kotlin
supabase.auth.signInWith(Google) // abre el navegador
// En la Activity, también al recibir un nuevo intent:
supabase.handleDeeplinks(intent)
// Una vez establecida la sesión por el SDK:
val accessToken = supabase.auth.currentSessionOrNull()?.accessToken
// GET /api/users/me/ con Authorization: Bearer <accessToken>
```

La configuración del SDK, el intent filter y el ciclo de vida deben seguir la
[guía oficial de Kotlin](https://supabase.com/docs/reference/kotlin/auth-signinwithoauth).
No iniciar llamadas a la API hasta tener sesión; manejar cancelación, errores y
renovación. En un 401 renovar mediante Supabase o volver a iniciar sesión; 403
indica perfil inactivo, conflicto de identidad o falta de permisos. La respuesta
500 indica un fallo interno; una falla de comunicación con Supabase durante
la autenticación se presenta actualmente como 401. No registrar tokens.

### Configuración externa pendiente

1. En Google Cloud, crear o reutilizar un proyecto, configurar la pantalla de
   consentimiento y usuarios de prueba cuando corresponda. Crear credenciales
   OAuth de aplicación web y registrar la URL de callback que muestra Supabase.
   Solicitar sólo `openid`, `email` y `profile` según corresponda.
2. En Supabase, habilitar Google e ingresar Client ID y Client Secret. El secreto
   queda exclusivamente en la configuración segura de Supabase. Configurar Site
   URL y URLs de redirección exactas para desarrollo y producción; agregar el
   deep link o App Link de Android cuando esté definido. Evitar comodines amplios
   en producción. No hay dominios ni identificadores de aplicación definidos aquí.
3. Configurar PKCE y callbacks en los clientes y probar el flujo real en cada
   entorno. No se requiere nueva variable de entorno de NexusBack.

Referencias: [Google en Supabase](https://supabase.com/docs/guides/auth/social-sign-in/auth-google),
[redirecciones](https://supabase.com/docs/guides/auth/redirect-urls) y
[JWT de Supabase](https://supabase.com/docs/guides/auth/jwts).


### Validación del access token

NexusBack consulta `get_user(token)` al servidor Auth del proyecto configurado.
Después usa `get_claims(token)` del SDK de Supabase (versión mínima 2.34.1):
el SDK comprueba el vencimiento y verifica firmas asimétricas contra JWKS del
proyecto; para tokens simétricos o sin `kid` delega la verificación a
`get_user`. Esta última ruta puede realizar una segunda consulta a Auth. La
indisponibilidad de Auth o de las claves necesarias rechaza la solicitud con
el error de autenticación existente.

Sobre los claims verificados NexusBack exige `iss` igual a la URL configurada
`SUPABASE_URL` seguida de `/auth/v1`, `aud` y `role` iguales a `authenticated`,
`is_anonymous` falso y `sub` UUID igual al usuario devuelto por Auth. Además
comprueba el estado y rol del usuario devuelto. Los datos de autorización
siguen siendo locales; la metadata del JWT no otorga permisos ni membresías.
Estos controles se aplican por igual a sesiones obtenidas mediante contraseña
y Google. No se requiere una clave de firma o variable de entorno adicional.

Las pruebas internas usan claves RSA de prueba y simulan la clave JWKS y la
respuesta de Auth; verifican realmente la firma asimétrica mediante el SDK.
Para la ruta simétrica simulan la aceptación o rechazo remoto y no prueban la
firma del servidor Supabase. El flujo OAuth real, las redirecciones y la
configuración del proveedor deben verificarse por separado después de configurar
Google Cloud, Supabase y los clientes.
