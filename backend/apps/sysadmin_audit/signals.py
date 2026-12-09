"""
Generic "every write gets audited" wiring — docs/09-SECURITY-COMPLIANCE.md §9.4,
docs/11-ROADMAP-AND-PHASES.md Phase 1 ("Immutable AuditLogEntry model +
middleware wired to every write"). Connected in apps.sysadmin_audit.apps.ready()
to every concrete model in our own LOCAL_APPS (not Django's built-ins, and not
AuditLogEntry itself). Signals — not a request middleware alone — are what
actually give "every write" coverage: they fire for saves from management
commands, Celery tasks, and data migrations too, not just HTTP views.
"""

import hmac

from django.conf import settings
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_save

from .audit import write_entry
from .models import AuditLogEntry

SENSITIVE_FIELDS = {"password", "code_hash"}
# Live secrets kept in plain columns: activation / set-password tokens, SHA
# consent and authorisation tokens, password history hashes, and outgoing
# message bodies (an activation email carries its link). Like `*_encrypted`
# fields, the trail keeps only a short hash, so it still shows *that* the
# value changed but never holds the value itself.
FINGERPRINTED_FIELDS = {
    "token",
    "consent_token",
    "authorization_token",
    "password_hash",
    "body_text",
    "html_context",
}
# Kept only as a short hash: free-text clinical answers and task details, the
# SBAR handover text, and a drawn consent signature (the signature itself).
CLINICAL_CONTENT_FIELDS = {
    "answers",
    "action_detail",
    "sbar",
    "image_png",
    "acknowledgement_note",
}


# Per model, where the field name is too common to hide everywhere: a
# notification's text can name the client it is about, so the trail keeps
# only a hash of it (owner's decision 2026-12-01).
MODEL_CONTENT_FIELDS = {
    "notifications.notification": {"title", "body", "subject_label"},
    # Free text; staff may mention a client despite the form asking them not to.
    "tenancy.platformfeedback": {"works_well", "needs_improvement", "follow_up"},
    # HIE traffic: bodies can hold registry and claim data about a client, so
    # the audit trail keeps them only as a hash (security review 2026-12-03).
    "dha_interop.shatransactionlog": {"request_payload", "response_payload"},
    "dha_interop.shacallbackevent": {"payload"},
    # Clinical narrative, saved on every autosave: the append-only trail keeps
    # each draft only as a hash, never the words (audit 2026-12-07).
    "care_pathway.psychotherapynote": {
        "sections",
        "generated_sections",
        "section_edits",
        "safety_detail",
        "safety_ack_reason",
        "history",
    },
    "mhp_program.psychotherapysession": {"session_notes", "goals", "extra"},
    "care_pathway.progressnote": {"text", "data"},
    "care_pathway.intakeassessment": {
        "presenting_concern",
        "history",
        "symptoms",
        "risk_notes",
        "formulation",
        "care_needs",
        "sections",
    },
    "care_pathway.careplan": {
        "formulation",
        "crisis_plan",
        "rationale",
        "what_matters",
        "disagreements",
        "family_involvement",
        "advance_statement",
    },
}


# Identifiers and contact details of a client or their emergency contact (DHA
# gap register G21). Low-entropy values: a plain hash of an 8-digit ID number
# is reversed by trying them all, so every fingerprint below is a keyed HMAC.
MODEL_PII_FIELDS = {
    "client_registry.patient": {
        "national_id",
        "passport_number",
        "id_document_number",
        "contact_phone",
        "contact_email",
        "address",
    },
    "client_registry.emergencycontact": {"id_number", "phone", "email", "address"},
    "client_registry.patientidentifier": {"value"},
}


def _is_content(instance, name):
    return name in CLINICAL_CONTENT_FIELDS or name in MODEL_CONTENT_FIELDS.get(
        instance._meta.label_lower, ()
    )


def _is_pii(instance, name):
    return name in MODEL_PII_FIELDS.get(instance._meta.label_lower, ())


def _is_fingerprinted(name):
    return name.endswith("_encrypted") or name in FINGERPRINTED_FIELDS


_PRE_SAVE_SNAPSHOTS = {}


def _local_app_labels():
    # Resolved via the app registry, not by splitting the module path: an
    # app may override its label (apps.security's is "platform_security"),
    # and a path-derived "security" would silently leave that app's models
    # — SecurityPolicy included — out of the audit trail entirely.
    from django.apps import apps as django_apps

    return {
        config.label
        for config in django_apps.get_app_configs()
        if config.name in settings.LOCAL_APPS
    } - {"sysadmin_audit"}


def _digest(value):
    # Keyed, so a fingerprint can't be matched against a guessed value by
    # anyone holding only the audit table (HMAC-SHA256 stays sound against a
    # quantum adversary). A SECRET_KEY rotation changes later fingerprints;
    # nothing compares fingerprints across one.
    key = hmac.new(settings.SECRET_KEY.encode(), b"citramac:audit-fingerprint:v1", "sha256")
    return hmac.new(key.digest(), str(value).encode(), "sha256").hexdigest()[:8]


def _fingerprint(value, label="encrypted"):
    # Encrypted secrets (SMTP password, SMS keys, payer credentials) are never
    # copied into the audit trail, not even as ciphertext — only a short hash,
    # so the entry still shows *that* the secret changed.
    if not value:
        return value
    return f"[{label} {_digest(value)}]"


def _redact(instance, name, value):
    if _is_content(instance, name):
        return _fingerprint(value, "clinical content")
    if _is_pii(instance, name):
        return _fingerprint(value, "personal data")
    if _is_fingerprinted(name):
        return _fingerprint(value)
    return value


def _serialize(instance, field_names=None):
    field_names = field_names or [f.name for f in instance._meta.concrete_fields]
    data = {}
    for name in field_names:
        if name in SENSITIVE_FIELDS:
            continue
        value = getattr(instance, name, None)
        value = str(value) if value is not None else None
        data[name] = _redact(instance, name, value)
    return data


def _capture_pre_save_snapshot(sender, instance, **kwargs):
    if not instance.pk:
        return
    try:
        old = sender._base_manager.get(pk=instance.pk)
    except sender.DoesNotExist:
        return
    _PRE_SAVE_SNAPSHOTS[(sender, instance.pk)] = _serialize(old)


def _log_save(sender, instance, created, **kwargs):
    field_names = [f.name for f in instance._meta.concrete_fields]
    new_values = _serialize(instance, field_names)

    if created:
        diff = {name: {"old": None, "new": value} for name, value in new_values.items()}
        action = AuditLogEntry.ACTION_CREATE
    else:
        old_values = _PRE_SAVE_SNAPSHOTS.pop((sender, instance.pk), {})
        diff = {
            name: {"old": old_values.get(name), "new": value}
            for name, value in new_values.items()
            if old_values.get(name) != value
        }
        action = AuditLogEntry.ACTION_UPDATE
        if not diff:
            return  # save() with no actual field changes — nothing to log

    write_entry(instance, action, diff)


def _log_delete(sender, instance, **kwargs):
    # The row itself is gone after this, so the entry carries its final
    # field values — otherwise the audit trail records *that* something was
    # deleted but not *what*, and the content survives only in backups.
    # Raw column values (attname, i.e. `organization_id` not `organization`):
    # a related row may already be gone mid-cascade, and resolving it here
    # would query — or fail on — something that no longer exists.
    diff = {}
    for field in instance._meta.concrete_fields:
        if field.name in SENSITIVE_FIELDS:
            continue
        value = getattr(instance, field.attname, None)
        value = str(value) if value is not None else None
        diff[field.name] = {"old": _redact(instance, field.name, value), "new": None}
    write_entry(instance, AuditLogEntry.ACTION_DELETE, diff)


_M2M_OPERATIONS = {"post_add": "ADD", "post_remove": "REMOVE", "pre_clear": "CLEAR"}


def _log_m2m(sender, instance, action, reverse, model, pk_set, **kwargs):
    """A many-to-many change (a user's roles or branches, a role's
    permissions, ...): which ids were added or removed, on which side. A clear
    is logged before it happens so the removed ids are still known."""
    operation = _M2M_OPERATIONS.get(action)
    if operation is None:
        return
    if action == "pre_clear":
        # No self-referencing many-to-many exists in our apps, so the owner
        # and target columns are told apart by their model.
        fks = [f for f in sender._meta.fields if f.related_model is not None]
        owner = next(f for f in fks if isinstance(instance, f.related_model))
        target = next(f for f in fks if f is not owner)
        pk_set = set(
            sender._base_manager.filter(**{owner.attname: instance.pk}).values_list(
                target.attname, flat=True
            )
        )
    if not pk_set:
        return
    write_entry(
        instance,
        AuditLogEntry.ACTION_UPDATE,
        {
            sender._meta.label_lower: {
                "old": None,
                "new": {"operation": operation, "ids": sorted(str(pk) for pk in pk_set)},
            }
        },
    )


def connect_audit_signals():
    from django.apps import apps as django_apps

    labels = _local_app_labels()
    for model in django_apps.get_models():
        if model._meta.app_label not in labels:
            continue
        if model is AuditLogEntry:
            continue
        pre_save.connect(_capture_pre_save_snapshot, sender=model, weak=False)
        post_save.connect(_log_save, sender=model, weak=False)
        post_delete.connect(_log_delete, sender=model, weak=False)
        for field in model._meta.local_many_to_many:
            through = field.remote_field.through
            if through._meta.auto_created:
                m2m_changed.connect(_log_m2m, sender=through, weak=False)
