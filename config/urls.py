"""Global URL configuration and API route aggregator."""

from django.urls import include, path

from config.health import HealthCheckView


urlpatterns = [
    path("api/health/", HealthCheckView.as_view(), name="health-check"),
    path("api/", include("apps.cloud.urls")),
    path("api/", include("apps.users.api.urls")),
    path("api/", include("apps.company.api.urls")),
    path("api/", include("apps.deadlines.api.urls")),
    path("api/dashboard/", include("apps.dashboard.urls")),
    path("api/billing/", include("apps.billing.urls")),
    path("api/accounting/", include("apps.accounting.urls")),
]
