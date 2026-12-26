# Backups moved to their own project (cron-backup-and-recovery); 0016 stays
# because it was applied on the servers. The table never held data: no
# server had the backup job installed.

from django.db import migrations

FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION sysadmin_audit_reject_backuprun_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'sysadmin_audit_backuprun is append-only: % is not permitted', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER backuprun_append_only
    BEFORE UPDATE OR DELETE ON sysadmin_audit_backuprun
    FOR EACH ROW EXECUTE FUNCTION sysadmin_audit_reject_backuprun_mutation();
"""


class Migration(migrations.Migration):

    dependencies = [
        ("sysadmin_audit", "0016_backup_run"),
    ]

    operations = [
        migrations.RunSQL(
            sql="""
            DROP TRIGGER IF EXISTS backuprun_append_only ON sysadmin_audit_backuprun;
            DROP FUNCTION IF EXISTS sysadmin_audit_reject_backuprun_mutation();
            """,
            reverse_sql=FUNCTION_SQL,
        ),
        migrations.DeleteModel(
            name="BackupRun",
        ),
    ]
