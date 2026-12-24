from celery import shared_task

from . import integrity


@shared_task
def seal_audit_trail():
    sealed = integrity.seal()
    return {"sealed": sealed.entry_count if sealed else 0}


@shared_task
def verify_audit_trail():
    """Daily: check the seal chain and recompute a slice of seals from their rows
    (integrity.verify). On failure, platform admins are told in-app,
    by email and SMS. The notice names periods only, never row content."""
    result = integrity.verify(full=False)
    if not result["ok"]:
        from apps.notifications.dispatch import EmailContent, notify, platform_admins
        from apps.notifications.models import Notification

        first = result["problems"][0]
        body = (
            f"The audit trail check found {len(result['problems'])} problem(s), first in "
            f"the period ending {first['period_end']}: {first['problem']}. Investigate "
            "before trusting the trail for that period."
        )
        notify(
            platform_admins(),
            category=Notification.CATEGORY_SYSTEM,
            severity=Notification.SEVERITY_CRITICAL,
            title="Audit trail integrity check failed",
            body=body,
            dedupe_key=f"audit-integrity:{first['period_end']}:{first['problem']}",
            email=EmailContent(
                subject="CITRAMAC audit trail integrity check failed", body_text=body
            ),
            sms_text="CITRAMAC: the audit trail integrity check failed. Check the platform console.",
        )
    return {"ok": result["ok"], "checked": result["checked"], "problems": len(result["problems"])}


@shared_task
def check_backup_heartbeat():
    """Hourly: alert platform admins when a backup or restore drill is overdue,
    failed, or left no off-server copy (apps.sysadmin_audit.backups)."""
    from . import backups

    result = backups.check()
    backups.alert(result)
    return {"ok": result["ok"], "problems": [p["code"] for p in result["problems"]]}
