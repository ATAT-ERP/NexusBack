from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.company.models import Company
from apps.dashboard.queries import analytics, summary
from apps.users.authentication import SupabaseBearerAuthentication


class DashboardQuerySerializer(serializers.Serializer):
    """Valida el alcance opcional de las consultas. @version 1.0"""

    company_id = serializers.UUIDField(required=False)


class DashboardView(APIView):
    """Resuelve empresas autorizadas antes de consultar cada dominio. @version 1.0"""

    authentication_classes = (SupabaseBearerAuthentication,)
    permission_classes = (IsAuthenticated,)

    def scope(self, request):
        """Incluye inactivas sólo al solicitarlas expresamente. @version 1.0"""
        query = DashboardQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        company_id = query.validated_data.get("company_id")
        companies = Company.objects.filter(memberships__user=request.user)
        if company_id is not None:
            companies = companies.filter(id=company_id)
            if not companies.exists():
                raise NotFound()
        else:
            companies = companies.filter(is_active=True)
        return companies, company_id


class SummaryView(DashboardView):
    """Devuelve el resumen de gestión autorizado. @version 1.0"""

    def get(self, request):
        """Consulta indicadores y elementos recientes. @version 1.0"""
        companies, company_id = self.scope(request)
        return Response(summary(request.user, companies, company_id))


class AnalyticsView(DashboardView):
    """Devuelve las series temporales autorizadas. @version 1.0"""

    def get(self, request):
        """Consulta las series del alcance elegido. @version 1.0"""
        companies, company_id = self.scope(request)
        return Response(analytics(request.user, companies, company_id))
