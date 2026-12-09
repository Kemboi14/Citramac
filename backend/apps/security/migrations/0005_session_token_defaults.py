from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("platform_security", "0004_security_alert_default_secrets")]

    operations = [
        migrations.AlterField(
            model_name="securitypolicy",
            name="session_timeout_minutes",
            field=models.PositiveSmallIntegerField(default=15),
        ),
        migrations.AlterField(
            model_name="securitypolicy",
            name="token_expiry_minutes",
            field=models.PositiveSmallIntegerField(default=15),
        ),
    ]
