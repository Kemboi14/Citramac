"""
Statutory forms. Which forms exist, their titles and who may sign them come from
settings.LEGAL_FORM_CATALOGUE, a list of
  {"key": ..., "title": ..., "signer_permissions": ["clinical.cosign", ...] or [],
   "signer_roles": ["Psychiatrist", ...] or [], "applies_to": [admission types]}
`signer_permissions` (catalogue codenames) is preferred. `signer_roles` names
roles; a role still matches after an Org Admin renames it, because a standard
role answers to its standard name too (apps.accounts.access.role_names).
VERIFY: the form numbers, titles and signing rules come from the statute / regulator
supplied by the project owner. Unset means no forms are offered.
"""

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.access import active_roles

from . import plan_extras
from .models import LegalForm


def catalogue():
    return list(getattr(settings, "LEGAL_FORM_CATALOGUE", None) or [])


def _spec(key):
    spec = next((f for f in catalogue() if f["key"] == key), None)
    if spec is None:
        raise ValidationError({"form_key": "That form is not in this facility's catalogue."})
    return spec


def _may_sign(user, spec):
    from apps.accounts.access import has_permission, role_names
    from apps.accounts.catalogue import current_codename

    # A codename folded into another (accounts 0035) means its replacement.
    permissions = [current_codename(c) for c in spec.get("signer_permissions") or []]
    roles = spec.get("signer_roles") or []
    if not (permissions or roles):
        # A form configured without named signers is signed by a credentialed
        # clinician (documents.credentialed), never by anyone at all.
        return has_permission(user, "documents.credentialed")
    if any(has_permission(user, codename) for codename in permissions):
        return True
    from apps.tenancy.context import platform_admin_context

    with platform_admin_context():  # only this user's own roles are read
        held = role_names(active_roles(user))
    return bool({name.strip().lower() for name in roles} & held)


def prepare(patient, user, form_key, content, admission=None):
    spec = _spec(form_key)
    return LegalForm.objects.create(
        organization_id=patient.organization_id,
        patient=patient,
        admission=admission,
        form_key=spec["key"],
        content=content or {},
        prepared_by=user,
    )


@transaction.atomic
def sign(form, user):
    from apps.accounts.practitioner_profile import require_current_licence

    require_current_licence(user)
    # Locked so a double submit can't sign twice or open two co-sign requests.
    form = LegalForm.objects.select_for_update().get(pk=form.pk)
    if form.status in ("SIGNED", "COSIGN_REQUESTED"):
        raise ValidationError({"detail": "This form is already signed or awaiting a co-signature."})
    spec = _spec(form.form_key)
    if _may_sign(user, spec):
        form.status, form.signed_by, form.signed_at = "SIGNED", user, timezone.now()
        form.save()
        return form
    # Not entitled to sign it: ask someone who is, rather than signing on their behalf.
    form.cosign_request = plan_extras.request_cosign(
        form.patient, user, "LEGAL_FORM", spec["title"], "LegalForm", str(form.pk)
    )
    form.status = "COSIGN_REQUESTED"
    form.save()
    return form


def complete_cosigned(request, user):
    """A senior's co-signature finishes the form — but only if they may sign this form."""
    from apps.accounts.practitioner_profile import require_current_licence

    require_current_licence(user)
    form = LegalForm.objects.select_for_update().get(pk=request.subject_id)
    if not _may_sign(user, _spec(form.form_key)):
        raise ValidationError({"detail": "You are not entitled to sign this form."})
    form.status, form.signed_by, form.signed_at = "SIGNED", user, timezone.now()
    form.save()
