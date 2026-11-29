"""Pruebas de autenticación y sincronización con Supabase Auth."""

import time
import uuid

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from types import SimpleNamespace
from unittest.mock import patch

from rest_framework import status
from rest_framework.test import APITestCase

from apps.users.models import User


class SupabaseAuthenticationAPITests(APITestCase):
    def setUp(self):
        self.auth_user = SimpleNamespace(
            id=uuid.uuid4(),
            email="supabase@example.com",
            aud="authenticated",
            role="authenticated",
            is_anonymous=False,
        )
        claims = {
            "iss": "https://example.invalid/auth/v1",
            "aud": "authenticated",
            "role": "authenticated",
            "is_anonymous": False,
            "sub": str(self.auth_user.id),
        }
        claims_patch = patch(
            "apps.users.authentication.supabase.auth.get_claims",
            return_value={"claims": claims},
        )
        claims_patch.start()
        self.addCleanup(claims_patch.stop)

    def test_valid_supabase_identity_without_local_profile_is_synchronized(self):
        with patch(
            "apps.users.authentication.supabase.auth.get_user",
            return_value=SimpleNamespace(user=self.auth_user),
        ):
            response = self.client.get(
                "/api/users/me/",
                HTTP_AUTHORIZATION="Bearer valid-token",
            )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], str(self.auth_user.id))
        self.assertEqual(response.data["email"], self.auth_user.email)
        local_user = User.objects.get(pk=self.auth_user.id)
        self.assertTrue(local_user.is_active)
        self.assertFalse(local_user.is_system_admin)

    def test_oauth_and_password_share_profile_and_ignore_metadata(self):
        self.auth_user.user_metadata = {"is_system_admin": True, "first_name": "Fake"}
        with patch(
            "apps.users.authentication.supabase.auth.get_user",
            return_value=SimpleNamespace(user=self.auth_user),
        ) as get_user:
            for token in ("google-session", "password-session"):
                response = self.client.get(
                    "/api/users/me/", HTTP_AUTHORIZATION=f"Bearer {token}"
                )
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(response.data["id"], str(self.auth_user.id))
            response = self.client.patch(
                "/api/users/me/", {"first_name": "Ana", "last_name": "Pérez"},
                format="json", HTTP_AUTHORIZATION="Bearer google-session",
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(get_user.call_count, 3)
        self.assertEqual(User.objects.count(), 1)
        user = User.objects.get(pk=self.auth_user.id)
        self.assertEqual((user.first_name, user.last_name), ("Ana", "Pérez"))
        self.assertFalse(user.is_system_admin)

    def test_rejects_unadmitted_supabase_identities(self):
        for field, value in (("aud", "other"), ("role", "service_role"),
                             ("is_anonymous", True), ("id", "invalid"), ("id", None)):
            with self.subTest(field=field, value=value):
                identity = SimpleNamespace(**vars(self.auth_user))
                setattr(identity, field, value)
                with patch("apps.users.authentication.supabase.auth.get_user",
                           return_value=SimpleNamespace(user=identity)):
                    response = self.client.get("/api/users/me/", HTTP_AUTHORIZATION="Bearer token")
                self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertFalse(User.objects.exists())

    def test_supabase_rejection_and_missing_token_do_not_create_profile(self):
        self.assertEqual(self.client.get("/api/users/me/").status_code, status.HTTP_401_UNAUTHORIZED)
        with patch("apps.users.authentication.supabase.auth.get_user", side_effect=ValueError):
            response = self.client.get("/api/users/me/", HTTP_AUTHORIZATION="Bearer invalid")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertFalse(User.objects.exists())

    def test_inactive_local_profile_is_rejected_even_with_valid_supabase_token(self):
        User.objects.create(
            id=self.auth_user.id,
            email=self.auth_user.email,
            is_active=False,
        )
        with patch(
            "apps.users.authentication.supabase.auth.get_user",
            return_value=SimpleNamespace(user=self.auth_user),
        ):
            response = self.client.get(
                "/api/users/me/",
                HTTP_AUTHORIZATION="Bearer valid-token",
            )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data["code"], "NEX-USR-002")

    def test_verified_email_conflict_does_not_link_identity_to_another_user(self):
        User.objects.create(id=uuid.uuid4(), email=self.auth_user.email)
        with patch(
            "apps.users.authentication.supabase.auth.get_user",
            return_value=SimpleNamespace(user=self.auth_user),
        ):
            response = self.client.get(
                "/api/users/me/",
                HTTP_AUTHORIZATION="Bearer valid-token",
            )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(User.objects.filter(pk=self.auth_user.id).exists())

    def test_login_synchronizes_supabase_identity_and_returns_its_uuid(self):
        session = SimpleNamespace(
            access_token="access-token",
            refresh_token="refresh-token",
            token_type="bearer",
            expires_in=3600,
        )
        with patch(
            "apps.users.authentication.login",
            return_value=SimpleNamespace(user=self.auth_user, session=session),
        ):
            response = self.client.post(
                "/api/users/login/",
                {"email": self.auth_user.email, "password": "password"},
                format="json",
            )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], str(self.auth_user.id))
        local_user = User.objects.get(pk=self.auth_user.id)
        self.assertTrue(local_user.is_active)
        self.assertFalse(local_user.is_system_admin)

    def test_login_rejects_inactive_local_profile(self):
        User.objects.create(
            id=self.auth_user.id,
            email=self.auth_user.email,
            is_active=False,
        )
        session = SimpleNamespace(
            access_token="access-token",
            refresh_token="refresh-token",
            token_type="bearer",
            expires_in=3600,
        )
        with patch(
            "apps.users.authentication.login",
            return_value=SimpleNamespace(user=self.auth_user, session=session),
        ):
            response = self.client.post(
                "/api/users/login/",
                {"email": self.auth_user.email, "password": "password"},
                format="json",
            )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data["code"], "NEX-USR-002")

    def test_registration_creates_profile_from_supabase_identity(self):
        with patch(
            "apps.users.authentication.register",
            return_value=SimpleNamespace(user=self.auth_user),
        ):
            response = self.client.post(
                "/api/users/register/",
                {"email": self.auth_user.email, "password": "password"},
                format="json",
            )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["id"], str(self.auth_user.id))
        self.assertTrue(User.objects.filter(pk=self.auth_user.id).exists())


class VerifiedClaimsAPITests(APITestCase):
    """Ejercita la verificación del SDK con una clave pública de prueba."""

    @classmethod
    def setUpTestData(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.public_key = jwt.algorithms.RSAAlgorithm.to_jwk(cls.key.public_key(), as_dict=True)

    def setUp(self):
        self.identity = SimpleNamespace(
            id=uuid.uuid4(), email="oauth@example.com", aud="authenticated",
            role="authenticated", is_anonymous=False,
        )
        self.claims = {
            "iss": "https://example.invalid/auth/v1", "aud": "authenticated",
            "sub": str(self.identity.id), "role": "authenticated",
            "is_anonymous": False, "exp": int(time.time()) + 3600,
        }

    def token(self, claims, key=None):
        """Firma un token de prueba compatible con la verificación JWKS del SDK. @version 1.0"""
        return jwt.encode(claims, key or self.key, algorithm="RS256", headers={"kid": "test"})

    def request_with(self, token):
        """Simula Auth y sólo la obtención de la clave pública del SDK. @version 1.0"""
        with patch("apps.users.authentication.supabase.auth.get_user",
                   return_value=SimpleNamespace(user=self.identity)) as get_user, patch(
            "apps.users.authentication.supabase.auth._fetch_jwks", return_value=self.public_key
        ):
            response = self.client.get("/api/users/me/", HTTP_AUTHORIZATION=f"Bearer {token}")
        get_user.assert_called_once_with(token)
        return response

    def test_valid_signed_token_authenticates(self):
        response = self.request_with(self.token(self.claims))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["id"], str(self.identity.id))

    def test_signature_and_claims_are_enforced_before_profile_creation(self):
        invalid_claims = (
            {"iss": "https://other.invalid/auth/v1"},
            {"iss": "https://accounts.google.com", "aud": "google-client"},
            {"aud": "other"}, {"sub": None}, {"sub": "invalid"},
            {"sub": str(uuid.uuid4())}, {"role": "service_role"},
            {"is_anonymous": True}, {"exp": int(time.time()) - 60}, {"exp": None},
        )
        tokens = [self.token({**self.claims, **changes}) for changes in invalid_claims]
        tokens.append(self.token(self.claims, self.other_key))
        original = self.token(self.claims)
        header, payload, signature = original.split(".")
        modified_payload = self.token({**self.claims, "role": "service_role"}).split(".")[1]
        tokens.append(f"{header}.{modified_payload}.{signature}")
        for token in tokens:
            with self.subTest(token_index=tokens.index(token)):
                self.assertEqual(self.request_with(token).status_code, 401)
                self.assertFalse(User.objects.exists())

    def test_missing_subject_is_rejected(self):
        claims = self.claims.copy()
        del claims["sub"]
        self.assertEqual(self.request_with(self.token(claims)).status_code, 401)
        self.assertFalse(User.objects.exists())

    def test_symmetric_verification_is_delegated_to_supabase(self):
        token = jwt.encode(self.claims, "test-secret-at-least-thirty-two-bytes", algorithm="HS256")
        user_response = SimpleNamespace(user=self.identity)
        with patch(
            "apps.users.authentication.supabase.auth.get_user",
            side_effect=[user_response, ValueError("invalid signature")],
        ) as get_user:
            response = self.client.get(
                "/api/users/me/", HTTP_AUTHORIZATION=f"Bearer {token}"
            )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(get_user.call_count, 2)
        self.assertFalse(User.objects.exists())

        with patch(
            "apps.users.authentication.supabase.auth.get_user", return_value=user_response
        ) as get_user:
            response = self.client.get(
                "/api/users/me/", HTTP_AUTHORIZATION=f"Bearer {token}"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(get_user.call_count, 2)
