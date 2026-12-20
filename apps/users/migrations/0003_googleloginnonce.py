from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("users", "0002_user_email")]

    operations = [
        migrations.CreateModel(
            name="GoogleLoginNonce",
            fields=[
                ("digest", models.CharField(max_length=64, primary_key=True, serialize=False)),
                ("expires_at", models.DateTimeField(db_index=True)),
            ],
        ),
    ]
