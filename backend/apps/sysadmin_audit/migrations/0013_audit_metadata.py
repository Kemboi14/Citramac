from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("sysadmin_audit", "0012_security_audit_actions")]

    operations = [
        migrations.AddField(model_name="auditlogentry", name="session_id", field=models.CharField(blank=True, max_length=64)),
        migrations.AddField(model_name="auditlogentry", name="outcome", field=models.CharField(blank=True, max_length=32)),
        migrations.AddField(model_name="auditlogentry", name="environment", field=models.CharField(blank=True, max_length=32)),
        migrations.AddField(model_name="auditlogentry", name="service", field=models.CharField(blank=True, max_length=64)),
    ]
