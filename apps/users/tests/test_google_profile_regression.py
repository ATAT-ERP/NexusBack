import uuid
from types import SimpleNamespace
from unittest.mock import patch

from rest_framework.test import APITestCase

from apps.company.models import CompanyMember
from apps.users.models import User


class GoogleProfileRegressionTests(APITestCase):
    def setUp(self):
        self.identity = SimpleNamespace(id=str(uuid.uuid4()), email='oauth-test@example.invalid',
                                        aud='authenticated', role='authenticated', is_anonymous=False)
        self.claims = {'iss': 'https://example.invalid/auth/v1', 'aud': 'authenticated',
                       'role': 'authenticated', 'is_anonymous': False, 'sub': self.identity.id}

    def test_first_bearer_can_read_own_detail_then_reuse_profile_without_memberships(self):
        self.identity.user_metadata = {'is_system_admin': True, 'first_name': 'untrusted'}
        with patch('apps.users.authentication.supabase.auth.get_user', return_value=SimpleNamespace(user=self.identity)), \
             patch('apps.users.authentication.supabase.auth.get_claims', return_value={'claims': self.claims}):
            for endpoint in (f'/api/users/{self.identity.id}/', '/api/users/me/', f'/api/users/{self.identity.id}/'):
                response = self.client.get(endpoint, HTTP_AUTHORIZATION='Bearer test-token')
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data['id'], self.identity.id)
        user = User.objects.get(pk=self.identity.id)
        self.assertEqual(User.objects.count(), 1)
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_system_admin)
        self.assertEqual(user.first_name, '')
        self.assertFalse(CompanyMember.objects.filter(user=user).exists())

    def test_first_bearer_cannot_read_another_users_profile(self):
        other = User.objects.create(id=uuid.uuid4(), email='other-test@example.invalid')
        with patch('apps.users.authentication.supabase.auth.get_user', return_value=SimpleNamespace(user=self.identity)), \
             patch('apps.users.authentication.supabase.auth.get_claims', return_value={'claims': self.claims}):
            response = self.client.get(f'/api/users/{other.id}/', HTTP_AUTHORIZATION='Bearer test-token')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['code'], 'NEX-USR-011')

    def test_inactive_profile_is_not_admitted(self):
        User.objects.create(id=self.identity.id, email=self.identity.email, is_active=False)
        with patch('apps.users.authentication.supabase.auth.get_user', return_value=SimpleNamespace(user=self.identity)), \
             patch('apps.users.authentication.supabase.auth.get_claims', return_value={'claims': self.claims}):
            response = self.client.get('/api/users/me/', HTTP_AUTHORIZATION='Bearer test-token')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['code'], 'NEX-USR-002')

    def test_missing_and_invalid_token_are_rejected(self):
        self.assertEqual(self.client.get('/api/users/me/').status_code, 401)
        with patch('apps.users.authentication.supabase.auth.get_user', side_effect=ValueError):
            response = self.client.get('/api/users/me/', HTTP_AUTHORIZATION='Bearer invalid-token')
        self.assertEqual(response.status_code, 401)
        self.assertFalse(User.objects.exists())

    def test_duplicate_email_is_not_linked_to_another_identity(self):
        User.objects.create(id=uuid.uuid4(), email=self.identity.email)
        with patch('apps.users.authentication.supabase.auth.get_user', return_value=SimpleNamespace(user=self.identity)), \
             patch('apps.users.authentication.supabase.auth.get_claims', return_value={'claims': self.claims}):
            response = self.client.get('/api/users/me/', HTTP_AUTHORIZATION='Bearer test-token')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['code'], 'NEX-USR-001')
        self.assertFalse(User.objects.filter(pk=self.identity.id).exists())
