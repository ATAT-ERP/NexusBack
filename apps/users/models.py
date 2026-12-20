from django.db import models


class User(models.Model):
    id = models.UUIDField(primary_key=True)
    email = models.EmailField(
        unique=True,
        null=True,
        blank=True,
    )
    first_name = models.CharField(max_length=150, blank=True, default="")
    last_name = models.CharField(max_length=150, blank=True, default="")
    avatar_path = models.CharField(
        max_length=500,
        blank=True,
        null=True,
    )
    is_active = models.BooleanField(default=True)
    is_system_admin = models.BooleanField(default=False)

    class Meta:
        db_table = "users"

    @property
    def is_authenticated(self):
        return True


class GoogleLoginNonce(models.Model):
    """Nonce pendiente de un intento de autenticación de Google."""

    digest = models.CharField(max_length=64, primary_key=True)
    expires_at = models.DateTimeField(db_index=True)
