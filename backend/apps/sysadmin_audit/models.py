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
        (ACTION_ACCOUNT_LOCKED, "Account Locked"),
        (ACTION_MFA_FAILED, "MFA Failed"),
        (ACTION_ACCESS_DENIED, "Access Denied"),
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
    session_id = models.CharField(max_length=64, blank=True)
    outcome = models.CharField(max_length=32, blank=True)
    environment = models.CharField(max_length=32, blank=True)
    service = models.CharField(max_length=64, blank=True)
    prev_hash = models.CharField(max_length=64, blank=True, db_index=True)
    entry_hash = models.CharField(max_length=64, blank=True, db_index=True)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ["-timestamp"]
        verbose_name_plural = "audit log entries"

    def __str__(self):
        return f"{self.timestamp:%Y-%m-%d %H:%M:%S} {self.action} {self.model}:{self.object_id}"

    def save(self, *args, **kwargs):
        if self.pk and AuditLogEntry.objects.filter(pk=self.pk).exists():
            raise PermissionError("AuditLogEntry rows are append-only and cannot be modified.")

        import hashlib
        import json

        from django.db import connection, transaction

        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(%s))", ["citramac:audit-chain"]
                    )

            previous = (
                AuditLogEntry.objects.filter(entry_hash__regex=r"^[0-9a-f]{64}$")
                .order_by("-timestamp", "-pk")
                .values_list("entry_hash", flat=True)
                .first()
            )
            self.prev_hash = previous or "GENESIS"

            payload = {
                "id": str(self.pk),
                "organization_id": str(self.organization_id) if self.organization_id else None,
                "branch_id": str(self.branch_id) if self.branch_id else None,
                "actor_user_id": str(self.actor_user_id) if self.actor_user_id else None,
                "actor_role": self.actor_role,
                "action": self.action,
                "model": self.model,
                "object_id": self.object_id,
                "field_diff": self.field_diff,
                "source_ip": str(self.source_ip) if self.source_ip else None,
                "request_id": self.request_id,
                "session_id": self.session_id,
                "outcome": self.outcome,
                "environment": self.environment,
                "service": self.service,
                "prev_hash": self.prev_hash,
            }
            canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
            self.entry_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("AuditLogEntry rows are append-only and cannot be deleted.")
