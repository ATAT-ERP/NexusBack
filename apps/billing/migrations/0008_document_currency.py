from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billing", "0007_fiscalprofile_accounting_accounts")]

    operations = [
        migrations.AddField(model_name=model, name="currency", field=models.CharField(choices=[("ARS", "Ars"), ("USD", "Usd"), ("EUR", "Eur"), ("BRL", "Brl")], default="ARS", max_length=3))
        for model in ("invoice", "creditnote")
    ] + [
        migrations.AddField(model_name=model, name="exchange_rate", field=models.DecimalField(decimal_places=12, default=1, max_digits=24))
        for model in ("invoice", "creditnote")
    ] + [
        migrations.AddField(model_name=model, name="exchange_rate_date", field=models.DateField(blank=True, null=True))
        for model in ("invoice", "creditnote")
    ] + [
        migrations.AddField(model_name=model, name="exchange_rate_source", field=models.CharField(choices=[("INTERNAL", "Internal"), ("FRANKFURTER", "Frankfurter"), ("MANUAL", "Manual")], default="INTERNAL", max_length=11))
        for model in ("invoice", "creditnote")
    ]
