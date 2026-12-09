from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0033_supervisor_standard_role")]

    operations = [
        migrations.AddField(model_name="user", name="totp_secret_encrypted", field=models.TextField(blank=True)),
        migrations.AddField(model_name="user", name="totp_enrolled_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="user", name="mfa_recovery_codes", field=models.JSONField(blank=True, default=list)),
    ]
