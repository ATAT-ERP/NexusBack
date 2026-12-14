from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from apps.company.tax_lookup import TaxLookupError, lookup_tax_id
from apps.users.authentication import SupabaseBearerAuthentication


class TaxLookupMinuteThrottle(SimpleRateThrottle):
    """Limita solicitudes fiscales por proceso en una ventana de un minuto."""
    rate = "25/min"
    scope = "tax_lookup_minute"

    def get_cache_key(self, request, view):
        """
        Usa una cuota local compartida por los usuarios. 
        @version 1.0
        """
        return self.cache_format % {"scope": self.scope, "ident": "global"}


class TaxLookupDayThrottle(TaxLookupMinuteThrottle):
    """
    Limita solicitudes fiscales por proceso en una ventana de un día.
    """
    rate = "900/day"
    scope = "tax_lookup_day"


class TaxLookupView(APIView):
    """Consulta fiscal complementaria para usuarios autenticados."""
    authentication_classes = (SupabaseBearerAuthentication,)
    permission_classes = (IsAuthenticated,)
    throttle_classes = (TaxLookupMinuteThrottle, TaxLookupDayThrottle)

    def get(self, request):
        """
        Valida el parámetro y devuelve datos fiscales referenciales. 
        @version 1.0
        """
        if set(request.query_params) != {"cuit"} or len(request.query_params.getlist("cuit")) != 1:
            raise serializers.ValidationError({"cuit": "Indique únicamente un CUIT."})
        try:
            result = lookup_tax_id(request.query_params["cuit"])
        except ValueError:
            raise serializers.ValidationError({"cuit": "El CUIT informado no es válido."})
        except TaxLookupError as exc:
            if exc.code == "not_found":
                return Response({"detail": "CUIT no encontrado."}, status=status.HTTP_404_NOT_FOUND)
            if exc.code == "rate_limit":
                return Response({"detail": "Se alcanzó el límite de consultas fiscales."}, status=status.HTTP_429_TOO_MANY_REQUESTS)
            return Response({"detail": "La consulta fiscal no está disponible temporalmente."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(result)
