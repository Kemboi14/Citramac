"""
Module access (owner's decision of 2026-12-03): each module opens only to the
people whose roles carry its permission. A Pharmacist (pharmacy.dispense) sees
the pharmacy and nothing else; registration needs records.registration; the
client record needs clinical.care.record; and so on.

Applied to every API view through DRF's DEFAULT_PERMISSION_CLASSES (and added
to the few views that set their own permission classes). A route is matched by
the longest prefix in RULES; its read and write permissions are each "any one
of". A route no rule names (sign-in, my profile, notifications, value sets,
platform and governance routes) keeps only the checks its own view makes.

Org Admin keeps exactly the access it had: its own views check it, and it is
never refused here. Super Admin holds no organisation permission and uses only
platform routes, which no rule names. Hiding a menu (frontend navConfig) is a
convenience; this is the control.
"""

from rest_framework.permissions import SAFE_METHODS, BasePermission

from .access import has_permission, is_org_admin

CLINICAL = "clinical.care.record"
REGISTRATION = "records.registration"
PHARMACY = "pharmacy.dispense"
LAB = ("laboratory.results.validate", "laboratory.results.unvalidated.view")
FINANCE = "finance.manage"
NACADA = "reports.nacada.send"
MOH = "reports.moh.compile"
ADMITTING_OFFICER = "clinical.admitting_officer"
SUPERVISION = "clinical.supervision.manage"


def _perms(*items):
    out = []
    for item in items:
        out.extend(item if isinstance(item, tuple) else (item,))
    return tuple(out)


# Finding a client by name or number: everyone whose work starts from a client.
FIND_CLIENT = _perms(REGISTRATION, CLINICAL, PHARMACY, LAB, FINANCE)

# (route prefix after api/v1/, permissions to read, permissions to write).
# `<x>` stands for any one path segment. The longest matching prefix wins.
RULES = [
    # ── Registration and the registry ──
    ("care/registrations/", FIND_CLIENT, _perms(REGISTRATION, CLINICAL)),
    ("care/registration/", _perms(REGISTRATION, CLINICAL), _perms(REGISTRATION, CLINICAL)),
    ("care/registration/search/", FIND_CLIENT, None),
    ("care/patients/", _perms(REGISTRATION, CLINICAL), _perms(REGISTRATION, CLINICAL)),
    ("care/merges/", _perms(REGISTRATION, CLINICAL), _perms(REGISTRATION, CLINICAL)),
    ("care/consent-templates/", _perms(REGISTRATION, CLINICAL), _perms(REGISTRATION, CLINICAL)),
    ("patients/", _perms(REGISTRATION, CLINICAL), _perms(REGISTRATION, CLINICAL)),
    (
        "patients/<x>/insurance-coverage/",
        _perms(REGISTRATION, CLINICAL, FINANCE),
        _perms(REGISTRATION, CLINICAL, FINANCE),
    ),
    ("appointments/", _perms(REGISTRATION, CLINICAL), _perms(REGISTRATION, CLINICAL)),
    # ── The client record ──
    ("care/clients/", _perms(CLINICAL), _perms(CLINICAL)),
    # The banner names the client on every screen that works with one.
    ("care/clients/<x>/banner/", FIND_CLIENT, _perms(CLINICAL)),
    # The pharmacy reads the orders it dispenses against; only prescribers write.
    ("care/clients/<x>/prescribing/", _perms(CLINICAL, PHARMACY), _perms(CLINICAL)),
    ("care/", _perms(CLINICAL), _perms(CLINICAL)),
    # Code lists every screen uses (no client data).
    ("care/valuesets/", None, None),
    ("care/address-config/", None, None),
    ("care/billing-services/", _perms(CLINICAL, FINANCE), _perms(CLINICAL, FINANCE)),
    ("care/billing/", _perms(CLINICAL, FINANCE), _perms(FINANCE)),
    ("care/labs/", _perms(CLINICAL, LAB), _perms(CLINICAL, LAB)),
    # The admitting officer reads the application and records the decision;
    # the legal views check the officer's permission themselves.
    ("care/legal/", _perms(CLINICAL, ADMITTING_OFFICER), _perms(CLINICAL, ADMITTING_OFFICER)),
    ("care/decisions/", _perms(CLINICAL, ADMITTING_OFFICER), _perms(CLINICAL)),
    # My Tasks lists only what is the person's own (assigned to them, decisions
    # waiting on them), whatever their module.
    ("care/my-tasks/", None, None),
    ("clinical/", _perms(CLINICAL), _perms(CLINICAL)),
    ("encounters/", _perms(CLINICAL, LAB), _perms(CLINICAL, LAB)),
    ("diagnoses/", _perms(CLINICAL), _perms(CLINICAL)),
    ("attachments/", _perms(CLINICAL), _perms(CLINICAL)),
    ("ipd/", _perms(CLINICAL), _perms(CLINICAL)),
    ("mhp/", _perms(CLINICAL), _perms(CLINICAL)),
    # The supervision queue: clinical staff, or a supervisor who manages it
    # without opening client records (the view decides who may do what).
    (
        "mhp/supervision-requests/",
        _perms(CLINICAL, SUPERVISION),
        _perms(CLINICAL, SUPERVISION),
    ),
    ("mhp/nacada-ndo-reports/", _perms(CLINICAL, NACADA), _perms(CLINICAL, NACADA)),
    ("mhp/nacada-settings/", _perms(CLINICAL, NACADA), _perms(CLINICAL, NACADA)),
    ("shr/", _perms(CLINICAL, FINANCE), _perms(CLINICAL, FINANCE)),
    # MOH registers and summaries: the health records officer (and Org Admin).
    ("moh/", _perms(MOH), _perms(MOH)),
    # ── Laboratory ──
    ("lab/", _perms(CLINICAL, LAB), _perms(CLINICAL, LAB)),
    # ── Pharmacy (stock writes are further limited to pharmacy.dispense) ──
    ("pharmacy/", _perms(CLINICAL, PHARMACY), _perms(CLINICAL, PHARMACY)),
    # ── Billing and claims ──
    ("billing/", _perms(FINANCE), _perms(FINANCE)),
    (
        "billing/orders-awaiting-payment/",
        _perms(FINANCE, CLINICAL, PHARMACY, LAB),
        _perms(FINANCE),
    ),
    ("billing/orders/<x>/<x>/emergency/", _perms(CLINICAL), _perms(CLINICAL)),
    ("claims/", _perms(FINANCE, CLINICAL), _perms(FINANCE)),
    ("claims/insurers/", _perms(FINANCE, CLINICAL, REGISTRATION), _perms(FINANCE)),
]


def _split(prefix):
    return [part for part in prefix.strip("/").split("/") if part]


_COMPILED = sorted(
    ((_split(prefix), read, write) for prefix, read, write in RULES),
    key=lambda rule: len(rule[0]),
    reverse=True,
)


def rule_for(path):
    """The (read, write) permissions for an API path, or None when no rule names it."""
    parts = _split(path.split("/api/v1/", 1)[-1])
    for prefix, read, write in _COMPILED:
        if len(parts) >= len(prefix) and all(
            want == "<x>" or want == got for want, got in zip(prefix, parts, strict=False)
        ):
            return read, write
    return None


def allowed(user, method, path):
    rule = rule_for(path)
    if rule is None:
        return True
    needed = rule[0] if method in SAFE_METHODS else rule[1]
    if not needed:
        return True
    if is_org_admin(user):
        return True
    return any(has_permission(user, codename) for codename in needed)


class ModuleAccess(BasePermission):
    message = "You don't have access to this part of the system. Ask your Org Admin."

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated) or user.is_superuser:
            return True  # IsAuthenticated / the platform checks decide these
        return allowed(user, request.method, request.path)
