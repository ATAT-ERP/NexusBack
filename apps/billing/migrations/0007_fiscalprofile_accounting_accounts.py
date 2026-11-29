import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0003_journalentry_unique_source"),
        ("billing", "0006_representation_files"),
    ]

    operations = [
        migrations.AddField(
            model_name="fiscalprofile",
            name=name,
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="+", to="accounting.account",
            ),
        )
        for name in ("receivable_account", "revenue_account", "vat_account")
    ]
