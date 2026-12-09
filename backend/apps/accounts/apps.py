from django.apps import AppConfig
from django.db.models.signals import m2m_changed, post_save


def _provision_roles(sender, instance, created, raw=False, **kwargs):
    """A new organisation starts with its own copy of the standard roles."""
    if created and not raw:
        from .roles import provision_organization_roles

        provision_organization_roles(instance)


def _audit_m2m_change(sender, instance, action, reverse, model, pk_set, **kwargs):
    if action not in ("post_add", "post_remove", "post_clear"):
        return
    from apps.sysadmin_audit.audit import write_event
    from apps.sysadmin_audit.models import AuditLogEntry

    if reverse:
        organization_id = getattr(instance, "organization_id", None)
        object_id = str(instance.pk)
        relation_model = f"accounts.{model._meta.model_name}"
    else:
        organization_id = getattr(instance, "organization_id", None)
        object_id = str(instance.pk)
        relation_model = f"accounts.{instance._meta.model_name}"

    operation = "CLEAR" if action == "post_clear" else ("ADD" if action == "post_add" else "REMOVE")
    write_event(
        organization_id,
        AuditLogEntry.ACTION_UPDATE,
        relation_model,
        object_id,
        {
            "operation": {"old": None, "new": operation},
            "changed_ids": {"old": None, "new": sorted(str(pk) for pk in (pk_set or []))},
            "relation": {"old": None, "new": sender._meta.label_lower},
        },
    )


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"

    def ready(self):
        from apps.accounts.models import Role, User
        from apps.tenancy.models import Organization

        post_save.connect(
            _provision_roles, sender=Organization, weak=False, dispatch_uid="provision_org_roles"
        )
        m2m_changed.connect(
            _audit_m2m_change,
            sender=User.roles.through,
            weak=False,
            dispatch_uid="audit_user_roles",
        )
        m2m_changed.connect(
            _audit_m2m_change,
            sender=User.branch_access.through,
            weak=False,
            dispatch_uid="audit_user_branch_access",
        )
        m2m_changed.connect(
            _audit_m2m_change,
            sender=Role.permissions.through,
            weak=False,
            dispatch_uid="audit_role_permissions",
        )
