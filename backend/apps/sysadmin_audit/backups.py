"""Backup heartbeat (DHA gap G08, backup part; G01-G07 are the job itself).

The backup job and restore drill run on the server, outside the application
(infra/vps/backup/citramac-backup), and record every run as a BackupRun with
`manage.py record_backup_run`. This module checks those records hourly and
reports what a person must look at:

- no successful backup within BACKUP_MAX_AGE_HOURS (the job stopped, or keeps failing);
- the newest backup failed;
- the newest successful backup has no off-server copy;
- no successful restore drill within BACKUP_DRILL_MAX_AGE_DAYS, or the newest one failed.

Because it alerts on absence, a job that never runs is caught as well as one
that fails. Before the job has reported anything at all the check stays quiet
unless BACKUP_HEARTBEAT_REQUIRED is set, so a server where backups are not set
up yet does not alert every hour; set it once the job is installed.
"""

from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import BackupRun


def _setting(name, default):
    return getattr(settings, name, default)


def check(now=None):
    """Return {"ok", "problems": [{"code", "message"}], "last_backup", "last_drill"}.
    Messages carry dates, names and counts only."""
    now = now or timezone.now()
    max_age = timedelta(hours=_setting("BACKUP_MAX_AGE_HOURS", 26))
    drill_max_age = timedelta(days=_setting("BACKUP_DRILL_MAX_AGE_DAYS", 8))
    required = _setting("BACKUP_HEARTBEAT_REQUIRED", False)

    runs = BackupRun.objects.all()
    if not required and not runs.exists():
        return {"ok": True, "problems": [], "last_backup": None, "last_drill": None}

    problems = []
    backups = runs.filter(kind=BackupRun.KIND_BACKUP)
    drills = runs.filter(kind=BackupRun.KIND_DRILL)
    newest_backup = backups.order_by("-finished_at").first()
    good_backup = backups.filter(outcome=BackupRun.OUTCOME_SUCCESS).order_by("-finished_at").first()
    newest_drill = drills.order_by("-finished_at").first()
    good_drill = drills.filter(outcome=BackupRun.OUTCOME_SUCCESS).order_by("-finished_at").first()

    if good_backup is None:
        problems.append({"code": "no-backup", "message": "No successful backup has been recorded."})
    elif now - good_backup.finished_at > max_age:
        problems.append(
            {
                "code": "backup-overdue",
                "message": "No successful backup since "
                f"{good_backup.finished_at:%Y-%m-%d %H:%M} UTC.",
            }
        )
    if newest_backup is not None and newest_backup.outcome == BackupRun.OUTCOME_FAILURE:
        problems.append(
            {
                "code": "backup-failed",
                "message": f"The backup at {newest_backup.finished_at:%Y-%m-%d %H:%M} UTC "
                f"failed: {newest_backup.detail or 'no detail'}.",
            }
        )
    if good_backup is not None and good_backup.offsite != BackupRun.OFFSITE_COPIED:
        problems.append(
            {
                "code": "no-offsite",
                "message": f"The newest backup ({good_backup.backup_name}) has no off-server "
                f"copy: {good_backup.get_offsite_display()}.",
            }
        )

    if good_drill is None:
        problems.append(
            {"code": "no-drill", "message": "No successful restore drill has been recorded."}
        )
    elif now - good_drill.finished_at > drill_max_age:
        problems.append(
            {
                "code": "drill-overdue",
                "message": "No successful restore drill since "
                f"{good_drill.finished_at:%Y-%m-%d} UTC.",
            }
        )
    if newest_drill is not None and newest_drill.outcome == BackupRun.OUTCOME_FAILURE:
        problems.append(
            {
                "code": "drill-failed",
                "message": f"The restore drill at {newest_drill.finished_at:%Y-%m-%d %H:%M} UTC "
                f"failed: {newest_drill.detail or 'no detail'}.",
            }
        )

    return {
        "ok": not problems,
        "problems": problems,
        "last_backup": good_backup,
        "last_drill": good_drill,
    }


def alert(result, now=None):
    """Tell platform admins in-app, by email and SMS. One notice per problem
    per day: the dedupe key carries the date, so a problem left unfixed is
    raised again each morning, never every hour."""
    if result["ok"]:
        return 0
    from apps.notifications.dispatch import EmailContent, notify, platform_admins
    from apps.notifications.models import Notification

    now = now or timezone.now()
    environment = _setting("ENVIRONMENT_NAME", "")
    body = " ".join(p["message"] for p in result["problems"])
    body = (
        f"Backup check on {environment}: {body} Until this is fixed, data lost on this "
        "server may not be recoverable. See infra/vps/backup/README.md."
    )
    codes = ",".join(p["code"] for p in result["problems"])
    return notify(
        platform_admins(),
        category=Notification.CATEGORY_SYSTEM,
        severity=Notification.SEVERITY_CRITICAL,
        title="Backup check failed",
        body=body,
        dedupe_key=f"backup-heartbeat:{environment}:{now:%Y-%m-%d}:{codes}",
        email=EmailContent(subject=f"CITRAMAC backup check failed ({environment})", body_text=body),
        sms_text=f"CITRAMAC {environment}: the backup check failed ({codes}). "
        "Check the platform console.",
    )
