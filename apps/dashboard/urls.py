from django.urls import path

from apps.dashboard.views import AnalyticsView, SummaryView

urlpatterns = [
    path("summary/", SummaryView.as_view(), name="dashboard-summary"),
    path("analytics/", AnalyticsView.as_view(), name="dashboard-analytics"),
]
