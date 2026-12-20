import uuid

import httpx

from django.conf import settings
from django.db import DatabaseError, IntegrityError
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import APIException, AuthenticationFailed, PermissionDenied
from supabase import create_client

from apps.users.models import User


supabase = create_client(settings.SUPABASE_URL, settings.SUPABASE_KEY)


class SupabaseBearerAuthentication(BaseAuthentication):
    """
    Autentica requests mediante un JWT Bearer emitido por Supabase Auth.

    @version 1.0
    @author Agustin
    """

    def authenticate(self, request):
        """
        Valida un Bearer presente y devuelve el perfil local activo del usuario.

        @version 1.5
        @param request: Solicitud HTTP autenticada mediante Bearer.
        @author Agustin
        """
        token = self._get_bearer_token(request)
        if token is None:
            return None

        return self.authenticate_token(token), token

    def authenticate_token(self, token):
        """Valida un token Supabase y devuelve su perfil local activo. @version 1.0"""

        try:
            response = supabase.auth.get_user(token)
            auth_user = response.user if response else None
            result = supabase.auth.get_claims(token)
            claims = result["claims"]
            if (
                not auth_user
                or auth_user.aud != "authenticated"
                or auth_user.role != "authenticated"
                or auth_user.is_anonymous
                or claims.get("iss") != f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1"
                or claims.get("aud") != "authenticated"
                or claims.get("role") != "authenticated"
                or claims.get("is_anonymous") is not False
                or uuid.UUID(str(claims.get("sub"))) != uuid.UUID(str(auth_user.id))
            ):
                raise ValueError("Supabase Auth did not return an admitted user.")
        except Exception as error:
            raise self._authentication_error() from error

        try:
            user = sync_user_profile(auth_user)
        except DatabaseError as error:
            raise APIException(
                {
                    "code": "NEX-USR-012",
                    "message": "Error interno al validar el perfil del usuario autenticado.",
                }
            ) from error

        if user is None:
            raise PermissionDenied(
                {
                    "code": "NEX-USR-001",
                    "message": "No fue posible autorizar la operación.",
                }
            )
        if not user.is_active:
            raise PermissionDenied(
                {
                    "code": "NEX-USR-002",
                    "message": "No fue posible autorizar la operación.",
                }
            )

        return user

    def authenticate_header(self, request):
        """
        Indica el esquema de autenticación requerido por la API.

        @version 1.0
        @param request: Solicitud HTTP sin autenticar.
        @author Agustin
        """
        return "Bearer"

    def _get_bearer_token(self, request):
        """
        Extrae un token Bearer del header Authorization cuando está presente.

        @version 1.1
        @param request: Solicitud HTTP que contiene el header Authorization.
        @author Agustin
        """
        authorization = get_authorization_header(request).split()
        if not authorization:
            return None
        if len(authorization) != 2 or authorization[0].lower() != b"bearer":
            raise self._authentication_error()

        try:
            return authorization[1].decode("utf-8")
        except UnicodeDecodeError as error:
            raise self._authentication_error() from error

    @staticmethod
    def _authentication_error():
        """
        Construye la respuesta uniforme para fallos de autenticación.

        @version 1.0
        @author Agustin
        """
        return AuthenticationFailed(
            {
                "code": "NEX-USR-010",
                "message": "No fue posible autenticar la solicitud.",
            }
        )


def register(email, password):
    """
    Registra un usuario mediante Supabase Auth.

    @version 1.0
    @param {email} Correo electrónico utilizado para crear la cuenta.
    @param {password} Contraseña utilizada para crear la cuenta.
    @author Agustin
    """
    return supabase.auth.sign_up({"email": email, "password": password})


def sync_user_profile(auth_user):
    """
    Crea el perfil local mínimo para una identidad autenticada por Supabase.

    @version 1.0
    @param {auth_user} Identidad devuelta por una respuesta autenticada de Supabase.
    @author Agustin
    """
    try:
        user, _ = User.objects.get_or_create(
            id=uuid.UUID(str(auth_user.id)),
            defaults={"email": auth_user.email},
        )
    except IntegrityError:
        # Otro perfil ya usa ese email; no vincularlo con una identidad distinta.
        return User.objects.filter(id=auth_user.id).first()
    return user


def login(email, password):
    """
    Inicia sesión mediante Supabase Auth.

    @version 1.0
    @param {email} Correo electrónico de la cuenta.
    @param {password} Contraseña de la cuenta.
    @author Agustin
    """
    return supabase.auth.sign_in_with_password({"email": email, "password": password})


def logout(access_token):
    """
    Cierra localmente la sesión de Supabase representada por un access token.

    @version 1.0
    @param {access_token}: JWT Bearer de la sesión que se desea cerrar.
    @author Agustin
    """
    response = httpx.post(
        f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1/logout",
        params={"scope": "local"},
        headers={
            "apikey": settings.SUPABASE_KEY,
            "Authorization": f"Bearer {access_token}",
        },
    )
    response.raise_for_status()


def change_password(access_token, current_password, new_password):
    """
    Actualiza la contraseña del usuario representado por un Bearer vigente.

    @version 1.0
    @param {access_token} JWT Bearer de la sesión autenticada.
    @param {current_password} Contraseña actual proporcionada por el usuario.
    @param {new_password} Nueva contraseña solicitada por el usuario.
    @author Agustin
    """
    response = httpx.put(
        f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1/user",
        headers={
            "apikey": settings.SUPABASE_KEY,
            "Authorization": f"Bearer {access_token}",
        },
        json={
            "current_password": current_password,
            "password": new_password,
        },
    )
    response.raise_for_status()
