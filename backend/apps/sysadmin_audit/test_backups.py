"""DHA gaps G01-G08 (backup part): recording backup / drill runs and the
hourly heartbeat that alerts when they stop, fail or leave no off-server copy."""

from datetime import timedelta
from io import StringIO

from django.core.management import CommandError, call_command
from django.db import DatabaseError, connection
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.notifications.models import Notification
from apps.tenancy.context import clear_tenant_context, platform_admin_context

from . import backups
from .models import BackupRun
from .tasks import check_backup_heartbeat


def _run(
    kind=BackupRun.KIND_BACKUP, outcome=BackupRun.OUTCOME_SUCCESS, ago=timedelta(hours=1), **kw
):
    finished = timezone.now() - ago
    defaults = {
        "offsite": BackupRun.OFFSITE_COPIED if kind == BackupRun.KIND_BACKUP else "N/A",
        "backup_name": "citramac-20261224T013000Z",
    }
    defaults.update(kw)
    return BackupRun.objects.create(
        kind=kind,
        outcome=outcome,
        started_at=finished - timedelta(minutes=4),
        finished_at=finished,
        **defaults,
    )


def _codes(result):
    return [p["code"] for p in result["problems"]]


class HeartbeatTests(TestCase):
    def test_quiet_before_the_job_has_reported_unless_required(self):
        self.assertTrue(backups.check()["ok"])
        with override_settings(BACKUP_HEARTBEAT_REQUIRED=True):
            self.assertEqual(_codes(backups.check()), ["no-backup", "no-drill"])

    def test_recent_backup_with_offsite_copy_and_recent_drill_is_ok(self):
        _run()
        _run(kind=BackupRun.KIND_DRILL, ago=timedelta(days=2), tables_restored=310)
        self.assertEqual(_codes(backups.check()), [])

    def test_overdue_backup_and_drill(self):
        _run(ago=timedelta(hours=27))
        _run(kind=BackupRun.KIND_DRILL, ago=timedelta(days=9))
        self.assertEqual(_codes(backups.check()), ["backup-overdue", "drill-overdue"])

    def test_newest_backup_failed_even_though_an_older_one_is_fresh(self):
        _run(ago=timedelta(hours=5))
        _run(outcome=BackupRun.OUTCOME_FAILURE, ago=timedelta(hours=1), detail="pg_dump exited 1")
        _run(kind=BackupRun.KIND_DRILL)
        result = backups.check()
        self.assertEqual(_codes(result), ["backup-failed"])
        self.assertIn("pg_dump exited 1", result["problems"][0]["message"])

    def test_backup_without_offsite_copy(self):
        _run(offsite=BackupRun.OFFSITE_NOT_CONFIGURED)
        _run(kind=BackupRun.KIND_DRILL)
        self.assertEqual(_codes(backups.check()), ["no-offsite"])

    def test_failed_drill(self):
        _run()
        _run(kind=BackupRun.KIND_DRILL, ago=timedelta(days=1))
        _run(kind=BackupRun.KIND_DRILL, outcome=BackupRun.OUTCOME_FAILURE, detail="restore failed")
        self.assertEqual(_codes(backups.check()), ["drill-failed"])

    def test_limits_follow_settings(self):
        _run(ago=timedelta(hours=3))
        _run(kind=BackupRun.KIND_DRILL)
        with override_settings(BACKUP_MAX_AGE_HOURS=2):
            self.assertEqual(_codes(backups.check()), ["backup-overdue"])


class HeartbeatAlertTests(TestCase):
    def setUp(self):
        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            User.objects.create_superuser(
                email="root@platform.test",
                password="Correct!Horse99",  # pragma: allowlist secret
            )

    def _notices(self):
        with platform_admin_context():
            return list(Notification.objects.filter(title="Backup check failed"))

    def test_a_failed_check_alerts_platform_admins_once_a_day(self):
        _run(ago=timedelta(hours=30))
        _run(kind=BackupRun.KIND_DRILL)
        self.assertEqual(check_backup_heartbeat()["problems"], ["backup-overdue"])
        check_backup_heartbeat()  # the next hour: same problem, same day
        (notice,) = self._notices()
        self.assertEqual(notice.severity, Notification.SEVERITY_CRITICAL)
        self.assertIn("No successful backup since", notice.body)

    def test_a_good_check_sends_nothing(self):
        _run()
        _run(kind=BackupRun.KIND_DRILL)
        self.assertTrue(check_backup_heartbeat()["ok"])
        self.assertEqual(self._notices(), [])


class RecordCommandTests(TestCase):
    SHA = "ab" * 32

    def _call(self, *args):
        out = StringIO()
        call_command("record_backup_run", *args, stdout=out)
        return out.getvalue()

    def test_records_a_backup(self):
        out = self._call(
            "--kind=BACKUP",
            "--outcome=SUCCESS",
            "--started=2026-12-24T01:30:00Z",
            "--finished=2026-12-24T01:34:10Z",
            "--name=citramac-20261224T013000Z",
            f"--sha256={self.SHA.upper()}",
            "--size=123456",
            "--offsite=COPIED",
            "--host=demo-vps",
            "--environment=demo",
        )
        self.assertIn("recorded BACKUP SUCCESS (250s)", out)
        run = BackupRun.objects.get()
        self.assertEqual(run.dump_sha256, self.SHA)
        self.assertEqual(run.size_bytes, 123456)
        self.assertEqual(run.offsite, BackupRun.OFFSITE_COPIED)

    def test_check_prints_the_heartbeat(self):
        out = self._call(
            "--kind=DRILL",
            "--outcome=FAILURE",
            "--started=2026-12-24T02:00:00Z",
            "--finished=2026-12-24T02:01:00Z",
            "--detail=pg_restore reported errors",
            "--check",
        )
        self.assertIn('"ok": false', out)
        self.assertIn("drill-failed", out)

    def test_rejects_bad_input(self):
        base = ["--kind=BACKUP", "--outcome=SUCCESS", "--started=2026-12-24T01:30:00Z"]
        for extra in (
            [],  # no --finished
            ["--finished=2026-12-24T01:00:00Z"],  # before start
            ["--finished=2026-12-24T01:34:00"],  # no zone
            ["--finished=2026-12-24T01:34:00Z", "--sha256=xyz"],
        ):
            with self.subTest(extra=extra), self.assertRaises(CommandError):
                self._call(*base, *extra)
        with self.assertRaises(CommandError):
            self._call()
        self.assertFalse(BackupRun.objects.exists())


class AppendOnlyTests(TestCase):
    def test_runs_cannot_be_changed_or_deleted(self):
        run = _run()
        with self.assertRaises(PermissionError):
            run.save()
        with self.assertRaises(PermissionError):
            run.delete()
        with self.assertRaises(PermissionError):
            BackupRun.objects.all().delete()

    def test_database_refuses_changes_too(self):
        run = _run()
        with self.assertRaises(DatabaseError), connection.cursor() as cur:
            cur.execute(
                "UPDATE sysadmin_audit_backuprun SET outcome = 'FAILURE' WHERE id = %s", [run.pk]
            )
