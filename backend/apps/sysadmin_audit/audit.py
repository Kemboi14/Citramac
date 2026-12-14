"""
Explicit audit-entry writer shared by the generic write-signal hooks
(signals.py) and by app code that needs to log something a signal can't
see — most importantly sensitive record **views** (not just edits), per
docs/09-SECURITY-COMPLIANCE.md §9.4: "Sensitive record views (not just
edits) must also be logged for psychiatric/SUD records specifically, per
Data Protection Act 'who accessed my file' accountability."
"""

from .context import get_audit_context
from .models import AuditLogEntry


def runtime_fields(context=None):
    """session / environment / service, shared by every audit row writer."""
    from django.conf import settings

    context = context or get_audit_context()
    return {
        "session_id": context["session_id"],
        "environment": settings.ENVIRONMENT_NAME,
        "service": "api" if context["request_id"] else "background",
    }


def write_event(
    organization_id,
    action,
    model,
    object_id,
    field_diff=None,
    outcome=AuditLogEntry.OUTCOME_SUCCESS,
):
    """Write an audit row for something that is not a single model instance."""
    context = get_audit_context()
    return AuditLogEntry.objects.create(
        outcome=outcome,
        **runtime_fields(context),
        organization_id=organization_id,
        branch_id=context["actor_branch_id"],
        actor_user_id=context["actor_user_id"],
        actor_role=context["actor_role"],
        action=action,
        model=model,
        object_id=str(object_id),
        field_diff=field_diff or {},
        source_ip=context["source_ip"],
        request_id=context["request_id"],
    )


def write_system_event(action):
    """SYSTEM_START / SYSTEM_STOP for this process: no organisation, host and pid."""
    import os
    import socket

    return write_event(None, action, "system.api", socket.gethostname(), {"pid": os.getpid()})


def _organization_id_of(instance):
    # An Organization row is its own tenant: without this its changes (the
    # NACADA reporting email, SMTP settings, theme…) were logged with no
    # organisation and never appeared in that organisation's audit log.
    if instance._meta.label == "tenancy.Organization":
        return instance.pk
    return getattr(instance, "organization_id", None)


def write_entry(instance, action, field_diff=None):
    return write_event(
        _organization_id_of(instance),
        action,
        f"{instance._meta.app_label}.{instance._meta.model_name}",
        instance.pk,
        field_diff,
    )


def log_view(instance):
    """Call from a view/serializer path whenever full sensitive content is returned to a user."""
    return write_entry(instance, AuditLogEntry.ACTION_VIEW)


def log_audit_log_view(organization_id, filters, page):
    """Record who opened the audit trail and with which filters — never any row content."""
    return write_event(
        organization_id,
        AuditLogEntry.ACTION_VIEW,
        "sysadmin_audit.auditlogentry",
        "list",
        {"filters": filters, "page": page},
    )
