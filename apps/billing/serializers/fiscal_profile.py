from rest_framework import serializers

from apps.accounting.enums import AccountType
from apps.accounting.models import Account
from apps.billing.models import FiscalProfile


class FiscalProfileSerializer(serializers.ModelSerializer):
    """
    Valida y expone la configuración fiscal sin editar datos de Company.
    @version 1.1
    @author Agustin
    """

    class Meta:
        model = FiscalProfile
        fields = (
            "company",
            "vat_condition",
            "gross_income",
            "business_start_date",
            "receivable_account",
            "revenue_account",
            "vat_account",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("company", "created_at", "updated_at")

    def validate(self, attrs):
        """
        Evita registrar más de un perfil fiscal para la Company indicada.
        @version 1.0
        @author Agustin
        """
        company = self.context.get("company")
        if (
            self.instance is None
            and company is not None
            and FiscalProfile.objects.filter(company=company).exists()
        ):
            raise serializers.ValidationError(
                {"company": "La compañía ya tiene un perfil fiscal."}
            )
        return attrs

    def get_fields(self):
        """
        Limita las cuentas configurables al plan de la empresa autorizada.
        @version 1.0
        @author Agustin
        """
        fields = super().get_fields()
        company = self.context["view"].get_company()
        for name, account_type in (
            ("receivable_account", AccountType.ASSET),
            ("revenue_account", AccountType.REVENUE),
            ("vat_account", AccountType.LIABILITY),
        ):
            fields[name].queryset = Account.objects.filter(
                company=company, is_active=True, account_type=account_type
            )
        return fields
