from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.users.api.views import (
    ChangePasswordView,
    LoginView,
    GoogleLoginView,
    GoogleNonceView,
    LogoutView,
    RegisterView,
    UserViewSet,
)


router = DefaultRouter()
router.register("users", UserViewSet, basename="user")

urlpatterns = [
    path("users/register/", RegisterView.as_view(), name="user-register"),
    path("users/login/", LoginView.as_view(), name="user-login"),
    path("users/login/google/nonce/", GoogleNonceView.as_view(), name="user-google-nonce"),
    path("users/login/google/", GoogleLoginView.as_view(), name="user-google-login"),
    path("users/logout/", LogoutView.as_view(), name="user-logout"),
    path(
        "users/password/change/",
        ChangePasswordView.as_view(),
        name="user-password-change",
    ),
] + router.urls
