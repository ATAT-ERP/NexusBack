from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.billing.services.exchange_rates import CURRENCIES, ExchangeRateUnavailable, get_exchange_rate
from apps.users.authentication import SupabaseBearerAuthentication


class ExchangeRateQuerySerializer(serializers.Serializer):
    """
    Valida la moneda solicitada.
    @version 1.0
    @author Agustin
    """

    currency = serializers.ChoiceField(choices=CURRENCIES)


class ExchangeRateView(APIView):
    """
    Consulta una cotización pública para un usuario autenticado.
    @version 1.0
    @author Agustin
    """

    authentication_classes = (SupabaseBearerAuthentication,)
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        """
        Valida la moneda y devuelve la cotización referencial.
        @version 1.0
        @author Agustin
        """
        if set(request.query_params) != {"currency"} or len(request.query_params.getlist("currency")) != 1:
            raise serializers.ValidationError({"currency": "Indique únicamente una moneda."})
        serializer = ExchangeRateQuerySerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        currency = serializer.validated_data["currency"]
        try:
            result = get_exchange_rate(currency)
        except ExchangeRateUnavailable:
            return Response({"detail": "La cotización no está disponible temporalmente."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({**result, "rate": str(result["rate"]), "date": result["date"].isoformat()})
