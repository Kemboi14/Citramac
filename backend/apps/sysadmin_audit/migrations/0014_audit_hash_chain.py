import hashlib
import json

from django.db import migrations, models


def backfill_chain(apps, schema_editor):
    AuditLogEntry = apps.get_model("sysadmin_audit", "AuditLogEntry")
    previous = "GENESIS"
    for entry in AuditLogEntry.objects.order_by("timestamp", "id").iterator(chunk_size=500):
        payload = {
            "id": str(entry.id),
            "organization_id": str(entry.organization_id) if entry.organization_id else None,
            "branch_id": str(entry.branch_id) if entry.branch_id else None,
            "actor_user_id": str(entry.actor_user_id) if entry.actor_user_id else None,
            "actor_role": entry.actor_role,
            "action": entry.action,
            "model": entry.model,
            "object_id": entry.object_id,
            "field_diff": entry.field_diff,
            "source_ip": str(entry.source_ip) if entry.source_ip else None,
            "request_id": entry.request_id,
            "session_id": entry.session_id,
            "outcome": entry.outcome,
            "environment": entry.environment,
            "service": entry.service,
            "prev_hash": previous,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        entry_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        AuditLogEntry.objects.filter(pk=entry.pk).update(prev_hash=previous, entry_hash=entry_hash)
        previous = entry_hash


class Migration(migrations.Migration):
    dependencies = [("sysadmin_audit", "0013_audit_metadata")]

    operations = [
        migrations.AddField(model_name="auditlogentry", name="prev_hash", field=models.CharField(blank=True, db_index=True, max_length=64)),
        migrations.AddField(model_name="auditlogentry", name="entry_hash", field=models.CharField(blank=True, db_index=True, max_length=64)),
        migrations.RunSQL(
            sql="DROP TRIGGER IF EXISTS auditlogentry_append_only ON sysadmin_audit_auditlogentry;",
            reverse_sql="",
        ),
        migrations.RunPython(backfill_chain, migrations.RunPython.noop),
        migrations.RunSQL(
            sql="""
            CREATE TRIGGER auditlogentry_append_only
            BEFORE UPDATE OR DELETE ON sysadmin_audit_auditlogentry
            FOR EACH ROW EXECUTE FUNCTION sysadmin_audit_reject_mutation();
            """,
            reverse_sql="DROP TRIGGER IF EXISTS auditlogentry_append_only ON sysadmin_audit_auditlogentry;",
        ),
    ]
