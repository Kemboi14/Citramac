import uuid

from django.db import models


class AppendOnlyQuerySet(models.QuerySet):
    """Blocks bulk update()/delete() at the ORM layer — see AuditLogEntry docstring."""

    def update(self, **kwargs):
        raise PermissionError("AuditLogEntry rows are append-only and cannot be updated.")

    def delete(self):
        raise PermissionError("AuditLogEntry rows are append-only and cannot be deleted.")


class AuditLogEntry(models.Model):
    """
    Immutable audit trail entry — docs/09-SECURITY-COMPLIANCE.md §9.4. Every
    create/update/delete on any model in LOCAL_APPS is logged automatically
    (see apps/sysadmin_audit/signals.py), plus explicit entries for
    security-sensitive events that aren't a model write (login, login
    failure, logout — see apps/accounts/auth_views.py).

    Deliberately not a ForeignKey to Organization/Branch/User: an audit
    entry must survive the deletion of the thing it describes (and Super
    Admin actions may have no organization at all), so these are plain
    UUID/string fields, not relations.

    Immutability is enforced twice: AppendOnlyQuerySet blocks .update()/
    .delete() via the ORM, and a Postgres trigger (migration 0005) rejects
    any UPDATE or DELETE on the table itself, so raw SQL, a bulk queryset
    bug or an injected statement can't rewrite history either. What neither
    layer covers: the table owner can still drop the trigger or TRUNCATE
    (Django's TransactionTestCase flush relies on TRUNCATE, so it is left
    alone). Full tamper-evidence against a compromised owner credential
    needs a separate non-owner app role plus hash-chained entries —
    docs/09-SECURITY-COMPLIANCE.md §9.4's remaining hardening item.
    """

    ACTION_CREATE = "CREATE"
    ACTION_UPDATE = "UPDATE"
    ACTION_DELETE = "DELETE"
    ACTION_VIEW = "VIEW"
    ACTION_ERASURE = "ERASURE"
    ACTION_LOGIN = "LOGIN"
    ACTION_LOGIN_FAILED = "LOGIN_FAILED"
    ACTION_LOGOUT = "LOGOUT"
    ACTION_DISCOVERY_FAILED = "DISCOVERY_FAILED"
    ACTION_ARCHIVE = "ARCHIVE"
    ACTION_RESTORE = "RESTORE"
    ACTION_LEGAL_HOLD = "LEGAL_HOLD"
    ACTION_SUPPORT_ACCESS = "SUPPORT_ACCESS"
    ACTION_EXPORT = "EXPORT"
    # Clinical content sent to the national Shared Health Record (DHA HIE).
    ACTION_HIE_DISCLOSURE = "HIE_DISCLOSURE"
    # A temporary record merged into an identified client, and its reversal
    # (apps.client_registry.identity — the PatientMerge ledger holds the detail).
    ACTION_IDENTITY_MERGE = "IDENTITY_MERGE"
    ACTION_IDENTITY_UNMERGE = "IDENTITY_UNMERGE"
    # An aggregate report (counts only, no client data) emailed out of the
    # system — the NACADA NDO report.
    ACTION_REPORT_SENT = "REPORT_SENT"
    # A staff member's professional profile submitted, verified or returned
    # (apps.accounts.practitioner_profile — PractitionerCredentialReview holds
    # what it said at that moment).
    ACTION_CREDENTIAL_SUBMIT = "CREDENTIAL_SUBMIT"
    ACTION_CREDENTIAL_VERIFY = "CREDENTIAL_VERIFY"
    ACTION_CREDENTIAL_RETURN = "CREDENTIAL_RETURN"
    ACTION_ACCOUNT_LOCKED = "ACCOUNT_LOCKED"
    ACTION_MFA_FAILED = "MFA_FAILED"
    ACTION_ACCESS_DENIED = "ACCESS_DENIED"
    # The API process started or stopped (gunicorn.conf.py).
    ACTION_SYSTEM_START = "SYSTEM_START"
    ACTION_SYSTEM_STOP = "SYSTEM_STOP"
    ACTION_CHOICES = [
        (ACTION_CREATE, "Create"),
        (ACTION_UPDATE, "Update"),
        (ACTION_DELETE, "Delete"),
        (ACTION_VIEW, "View"),
        (ACTION_ERASURE, "Right-to-Erasure Executed"),
        (ACTION_LOGIN, "Login"),
        (ACTION_LOGIN_FAILED, "Login Failed"),
        (ACTION_LOGOUT, "Logout"),
        (ACTION_DISCOVERY_FAILED, "Tenant Discovery Failed"),
        (ACTION_ARCHIVE, "Record Archived"),
        (ACTION_RESTORE, "Record Restored from Archive"),
        (ACTION_LEGAL_HOLD, "Legal Hold Changed"),
        (ACTION_SUPPORT_ACCESS, "Platform Support Access (tenant-approved)"),
        (ACTION_EXPORT, "Patient Record Exported (data subject request)"),
        (ACTION_HIE_DISCLOSURE, "Disclosed to the national Shared Health Record"),
        (ACTION_IDENTITY_MERGE, "Temporary record merged into an identified client"),
        (ACTION_IDENTITY_UNMERGE, "Identity merge reversed"),
        (ACTION_REPORT_SENT, "Aggregate report sent by email"),
        (ACTION_CREDENTIAL_SUBMIT, "Professional profile submitted"),
        (ACTION_CREDENTIAL_VERIFY, "Professional profile verified"),
        (ACTION_CREDENTIAL_RETURN, "Professional profile returned for changes"),
        (ACTION_ACCOUNT_LOCKED, "Account locked"),
        (ACTION_MFA_FAILED, "Sign-in code rejected"),
        (ACTION_ACCESS_DENIED, "Access denied"),
        (ACTION_SYSTEM_START, "Application started"),
        (ACTION_SYSTEM_STOP, "Application stopped"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization_id = models.UUIDField(null=True, blank=True, db_index=True)
    branch_id = models.UUIDField(null=True, blank=True)
    actor_user_id = models.UUIDField(null=True, blank=True, db_index=True)
    actor_role = models.CharField(max_length=100, blank=True)
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    model = models.CharField(max_length=150, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    field_diff = models.JSONField(default=dict, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)
    source_ip = models.GenericIPAddressField(null=True, blank=True)
    request_id = models.CharField(max_length=64, blank=True)
    # Sign-in session (JWT `sid` claim), never a token or a cookie value.
    session_id = models.CharField(max_length=64, blank=True)
    OUTCOME_SUCCESS = "SUCCESS"
    OUTCOME_FAILURE = "FAILURE"
    OUTCOME_DENIED = "DENIED"
    OUTCOME_CHOICES = [
        (OUTCOME_SUCCESS, "Success"),
        (OUTCOME_FAILURE, "Failure"),
        (OUTCOME_DENIED, "Denied"),
    ]
    # A row is written in the same transaction as what it records, so a
    # change that rolled back leaves no row: anything not marked otherwise
    # succeeded. Refusals and failed sign-ins say so.
    outcome = models.CharField(
        max_length=16, choices=OUTCOME_CHOICES, default=OUTCOME_SUCCESS, blank=True
    )
    environment = models.CharField(max_length=32, blank=True)
    # "api" inside an HTTP request, "background" for Celery and commands.
    service = models.CharField(max_length=32, blank=True)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ["-timestamp"]
        verbose_name_plural = "audit log entries"
        # Sealing reads by time range every 15 minutes, and the audit log
        # pages list newest first; both scanned the whole table without it.
        indexes = [models.Index(fields=["timestamp", "id"], name="audit_timestamp_id_idx")]

    def __str__(self):
        return f"{self.timestamp:%Y-%m-%d %H:%M:%S} {self.action} {self.model}:{self.object_id}"

    def save(self, *args, **kwargs):
        if self.pk and AuditLogEntry.objects.filter(pk=self.pk).exists():
            raise PermissionError("AuditLogEntry rows are append-only and cannot be modified.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("AuditLogEntry rows are append-only and cannot be deleted.")


class AuditSeal(models.Model):
    """One link of the audit trail's tamper-evident chain (DHA gap G22).

    Every 15 minutes the rows written in one period (`period_start`,
    `period_end`] are hashed in order and sealed with a keyed HMAC that also
    covers the previous seal. A row changed, removed or back-dated into a
    sealed period no longer matches its seal; a seal removed or altered breaks
    the chain. The key is not in the database, so someone holding only the
    database cannot re-seal what they changed. Sealing runs behind the writes,
    so it never holds a lock on the write path. Append-only, like the trail.
    """

    sealed_at = models.DateTimeField(auto_now_add=True)
    period_start = models.DateTimeField(null=True, blank=True)  # None: from the first row
    period_end = models.DateTimeField()
    entry_count = models.PositiveIntegerField()
    prev_seal_hash = models.CharField(max_length=64)
    seal_hash = models.CharField(max_length=64)
    # Which key sealed it (a short hash of the key), so a rotated key reads as
    # "sealed under another key", not as tampering.
    key_id = models.CharField(max_length=16)
    # The row fields hashed; adding a column to the trail later doesn't break
    # seals already made.
    hash_version = models.PositiveSmallIntegerField(default=1)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ["period_end"]

    def save(self, *args, **kwargs):
        if self.pk and AuditSeal.objects.filter(pk=self.pk).exists():
            raise PermissionError("AuditSeal rows are append-only and cannot be modified.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("AuditSeal rows are append-only and cannot be deleted.")


class BackupRun(models.Model):
    """One run of the server's backup job or restore drill (DHA gaps G01-G08).

    The job runs on the host, outside the application (infra/vps/backup), and
    reports each run here with `manage.py record_backup_run`. The hourly
    heartbeat (apps.sysadmin_audit.backups) alerts platform admins when a
    backup or drill is overdue, failed, or left no off-server copy, so a job
    that stops running at all is noticed too. Holds checksums, sizes and
    timings only, never data. Append-only, like the trail.
    """

    KIND_BACKUP = "BACKUP"
    KIND_DRILL = "DRILL"
    KIND_CHOICES = [(KIND_BACKUP, "Backup"), (KIND_DRILL, "Restore drill")]

    OUTCOME_SUCCESS = "SUCCESS"
    OUTCOME_FAILURE = "FAILURE"
    OUTCOME_CHOICES = [(OUTCOME_SUCCESS, "Success"), (OUTCOME_FAILURE, "Failure")]

    OFFSITE_COPIED = "COPIED"
    OFFSITE_NOT_CONFIGURED = "NOT_CONFIGURED"
    OFFSITE_FAILED = "FAILED"
    OFFSITE_NOT_APPLICABLE = "N/A"
    OFFSITE_CHOICES = [
        (OFFSITE_COPIED, "Copied off the server"),
        (OFFSITE_NOT_CONFIGURED, "No off-server destination configured"),
        (OFFSITE_FAILED, "Off-server copy failed"),
        (OFFSITE_NOT_APPLICABLE, "Not applicable"),
    ]

    recorded_at = models.DateTimeField(auto_now_add=True)
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    outcome = models.CharField(max_length=10, choices=OUTCOME_CHOICES)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField()
    host = models.CharField(max_length=100, blank=True)
    environment = models.CharField(max_length=30, blank=True)
    # The backup set: the database dump, and for BACKUP the uploaded files.
    # A drill names the set it restored.
    backup_name = models.CharField(max_length=200, blank=True)
    dump_sha256 = models.CharField(max_length=64, blank=True)
    size_bytes = models.BigIntegerField(null=True, blank=True)
    offsite = models.CharField(
        max_length=20, choices=OFFSITE_CHOICES, default=OFFSITE_NOT_APPLICABLE
    )
    # Drill only: tables restored, and the time to a usable database (RTO).
    tables_restored = models.PositiveIntegerField(null=True, blank=True)
    # Short, operator-facing; the job never puts row content here.
    detail = models.CharField(max_length=500, blank=True)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ["-finished_at"]
        indexes = [models.Index(fields=["kind", "-finished_at"])]

    @property
    def duration_seconds(self):
        return int((self.finished_at - self.started_at).total_seconds())

    def save(self, *args, **kwargs):
        if self.pk and BackupRun.objects.filter(pk=self.pk).exists():
            raise PermissionError("BackupRun rows are append-only and cannot be modified.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("BackupRun rows are append-only and cannot be deleted.")
