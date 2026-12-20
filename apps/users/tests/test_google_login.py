"""Pruebas del intercambio de credenciales de Google con Auth simulado."""

import hashlib
import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from django.utils import timezone
from rest_framework.test import APITestCase
from supabase_auth.errors import AuthApiError

from apps.users.models import GoogleLoginNonce, User


class GoogleLoginTests(APITestCase):
    def setUp(self):
        self.identity = SimpleNamespace(id=uuid.uuid4(), email="google@example.com",
                                        aud="authenticated", role="authenticated", is_anonymous=False)
        self.session = SimpleNamespace(access_token="access", refresh_token="refresh",
                                       token_type="bearer", expires_in=3600)
        self.claims = {"iss": "https://example.invalid/auth/v1", "aud": "authenticated",
                       "role": "authenticated", "is_anonymous": False, "sub": str(self.identity.id)}
        self.client_patch = patch("apps.users.api.views.create_client")
        self.supabase = self.client_patch.start().return_value
        self.addCleanup(self.client_patch.stop)
        self.supabase.auth.sign_in_with_id_token.return_value = SimpleNamespace(
            user=self.identity, session=self.session)
        get_user = patch("apps.users.authentication.supabase.auth.get_user",
                         return_value=SimpleNamespace(user=self.identity))
        claims = patch("apps.users.authentication.supabase.auth.get_claims",
                       return_value={"claims": self.claims})
        get_user.start()
        claims.start()
        self.addCleanup(get_user.stop)
        self.addCleanup(claims.stop)

    def nonce(self):
        """Solicita un nonce al endpoint público. @version 1.0"""
        return self.client.post("/api/users/login/google/nonce/", {}, format="json").data["nonce"]

    def login(self, nonce):
        """Envía una credencial simulada y el nonce indicado. @version 1.0"""
        return self.client.post("/api/users/login/google/", {"id_token": "google-token", "nonce": nonce}, format="json")

    def test_success_creates_profile_and_returns_supabase_session(self):
        nonce = self.nonce()
        response = self.login(nonce)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {"id": str(self.identity.id), "access_token": "access",
                                        "refresh_token": "refresh", "expires_in": 3600, "token_type": "bearer"})
        self.supabase.auth.sign_in_with_id_token.assert_called_once_with(
            {"provider": "google", "token": "google-token", "nonce": nonce})
        self.assertTrue(User.objects.filter(id=self.identity.id, is_active=True, is_system_admin=False).exists())

    def test_existing_inactive_and_conflicting_profiles(self):
        user = User.objects.create(id=self.identity.id, email=self.identity.email)
        self.assertEqual(self.login(self.nonce()).status_code, 200)
        user.is_active = False
        user.save()
        self.assertEqual(self.login(self.nonce()).status_code, 403)
        user.delete()
        User.objects.create(id=uuid.uuid4(), email=self.identity.email)
        self.assertEqual(self.login(self.nonce()).status_code, 403)
        self.assertFalse(User.objects.filter(id=self.identity.id).exists())

    def test_nonce_missing_invalid_expired_and_reused(self):
        self.assertEqual(self.client.post("/api/users/login/google/", {"id_token": "token"}, format="json").status_code, 400)
        self.assertEqual(self.login("x" * 43).status_code, 401)
        nonce = self.nonce()
        GoogleLoginNonce.objects.filter(digest=hashlib.sha256(nonce.encode()).hexdigest()).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.login(nonce).status_code, 401)
        nonce = self.nonce()
        self.assertEqual(self.login(nonce).status_code, 200)
        self.assertEqual(self.login(nonce).status_code, 401)
        self.assertEqual(self.supabase.auth.sign_in_with_id_token.call_count, 1)

    def test_supabase_rejection_and_network_error(self):
        for error, expected in ((AuthApiError("invalid credential or audience", 400, "bad_jwt"), 401),
                                (AuthApiError("rate limited", 429, "over_request_rate_limit"), 429),
                                (httpx.ConnectError("offline"), 502)):
            with self.subTest(expected=expected):
                self.supabase.auth.sign_in_with_id_token.side_effect = error
                nonce = self.nonce()
                self.assertEqual(self.login(nonce).status_code, expected)
                self.assertEqual(self.login(nonce).status_code, 401)
        self.assertFalse(User.objects.exists())

    def test_session_must_match_verified_identity(self):
        self.supabase.auth.sign_in_with_id_token.return_value.user = SimpleNamespace(id=uuid.uuid4())
        self.assertEqual(self.login(self.nonce()).status_code, 401)

    def test_invalid_supabase_session_is_rejected(self):
        with patch("apps.users.authentication.supabase.auth.get_user", side_effect=ValueError):
            response = self.login(self.nonce())
        self.assertEqual(response.status_code, 401)
        self.assertFalse(User.objects.exists())
