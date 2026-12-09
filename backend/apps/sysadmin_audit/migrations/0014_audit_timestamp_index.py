from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models


class Migration(migrations.Migration):
    # CONCURRENTLY can't run in a transaction, and doesn't block writes to the
    # audit table while the index builds on a large trail.
    atomic = False

    dependencies = [("sysadmin_audit", "0013_audit_seal")]

    operations = [
        AddIndexConcurrently(
            model_name="auditlogentry",
            index=models.Index(fields=["timestamp", "id"], name="audit_timestamp_id_idx"),
        ),
    ]
