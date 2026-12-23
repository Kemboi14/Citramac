"""
Read-only probe of the configured DHA HIE (normally UAT / sandbox).

Checks, in order, the things DHA's go-live guide asks an integration to get
right first (hie_spec/guides/goLive.md, Phase 1):

1. sign-in with the service account (and how long it took);
2. each SHA branch's FR code in the Facility Registry;
3. each SHA branch's status-callback registration, read back from the HIE
   (claims__guides__status-callbacks.md, troubleshooting list);
4. the Shared Health Record security-label catalogue (R, PSY, SUD present);
5. with a UAT test identifier: a Client Registry search, an eligibility check
   and an interventions lookup.

It prints the *shape* of each answer (field names and value types, values
masked) so the open VERIFY items in hie_spec/SOURCE.md can be settled against
real responses. The fields those items are about — the eligibility coverage
status vocabulary, statusCode / statusDesc, scheme names — are enumerations,
not personal data, and are printed as received.

Nothing is written except the ShaTransactionLog rows every HIE call leaves, the
branches' Facility Registry snapshot and the callback health record. Use only
UAT test identities. Exits non-zero when a check fails.

    python manage.py dha_uat_probe
    python manage.py dha_uat_probe --id-type "National ID" --id-number <UAT test id>
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.dha_interop import hie_api, registries
from apps.tenancy.context import platform_admin_context
from apps.tenancy.models import Branch

# Eligibility fields whose values the VERIFY items need to see verbatim.
UNMASKED_KEYS = frozenset(
    {
        "status",
        "statusCode",
        "statusDesc",
        "schemeName",
        "memberType",
        "reason",
        "possibleSolution",
        "isAlive",
        "whitelistedForOTP",
        "facilityBiometricsEnforced",
        "accessPoint",
        "paymentMechanism",
        "fund",
        "shaContractStatus",
        "operationalStatus",
        "facilityLicenseStatus",
    }
)


def shape(value, depth=0, key=""):
    """Field names and types, values masked — except enumeration-like fields."""
    if isinstance(value, dict):
        if depth >= 4:
            return "{…}"
        return {k: shape(v, depth + 1, k) for k, v in value.items()}
    if isinstance(value, list):
        return [shape(value[0], depth + 1, key)] if value else []
    if isinstance(value, str):
        if key in UNMASKED_KEYS and len(value) <= 120:
            return value
        # Upper-case enum-like tokens are what the VERIFY items need to see.
        if value and value.replace("_", "").replace("-", "").isalpha() and value.isupper():
            return value
        return f"<str len={len(value)}>"
    if isinstance(value, bool) and key in UNMASKED_KEYS:
        return value
    return type(value).__name__


def coverage_statuses(body):
    """Every distinct schemes[].coverage.status in an eligibility answer."""
    seen = []
    for scheme in (body or {}).get("schemes") or []:
        status = str(((scheme or {}).get("coverage") or {}).get("status") or "")
        if status and status not in seen:
            seen.append(status)
    return seen


class Command(BaseCommand):
    help = "Read-only probe of the configured DHA HIE (UAT): prints response shapes."

    def add_arguments(self, parser):
        parser.add_argument(
            "--id-type", default="", choices=["", *registries.CLIENT_ID_TYPE_VALUES]
        )
        parser.add_argument("--id-number", default="")

    def ok(self, text):
        self.stdout.write(self.style.SUCCESS("OK   ") + text)

    def fail(self, text):
        self.failures += 1
        self.stdout.write(self.style.ERROR("FAIL ") + text)

    def warn(self, text):
        self.stdout.write(self.style.WARNING("WARN ") + text)

    def handle(self, *args, **options):
        self.failures = 0
        result = hie_api.test_connection()
        if result["success"]:
            self.ok(result["message"])
        else:
            self.fail(result["message"])
        for warning in result.get("warnings") or []:
            self.warn(warning)
        if not result["success"]:
            raise CommandError("Could not sign in to the HIE; nothing else was checked.")
        with platform_admin_context():
            branches = list(
                Branch.objects.unscoped().filter(is_active=True).exclude(sha_fr_code="")
            )
            if not branches:
                self.warn("No active branch has an SHA FR code: nothing facility-scoped to check.")
            self._facilities(branches)
            self._callbacks([b for b in branches if b.sha_claims_enabled])
            self._labels(branches)
            if options["id_type"] and options["id_number"]:
                self._client(branches, options["id_type"], options["id_number"])
        if self.failures:
            raise CommandError(f"{self.failures} check(s) failed.")

    def _facilities(self, branches):
        for branch in branches:
            try:
                registries.verify_branch_facility(branch)
            except registries.RegistryError as exc:
                self.fail(f"Facility {branch.name}: {exc.message}")
                continue
            if branch.registry_status == Branch.REGISTRY_VERIFIED:
                self.ok(f"Facility {branch.name} ({branch.sha_fr_code}) is in the registry")
            else:
                self.fail(f"Facility {branch.name}: {branch.registry_problem}")
            self.stdout.write("     " + repr(shape(branch.registry_record)))

    def _callbacks(self, branches):
        from apps.insurance_claims.sha_callbacks import check_callbacks
        from apps.insurance_claims.sha_eligibility import ShaError

        for branch in branches:
            try:
                checks = check_callbacks(branch)
            except ShaError as exc:
                self.fail(f"Callbacks for {branch.name}: {exc.message}")
                continue
            for check in checks:
                label = f"{check['entity_type']} callbacks for {branch.name}"
                if check["healthy"]:
                    self.ok(label)
                else:
                    self.fail(f"{label}: {' '.join(check['problems'])}")

    def _labels(self, branches):
        from apps.dha_interop import shr

        branch = branches[0] if branches else None
        if branch is None:
            return
        try:
            # Read from DHA now: a cached catalogue would not test the HIE.
            catalogue = shr.label_catalogue(branch, branch.organization_id, fresh=True)
        except shr.ShrError as exc:
            self.fail(f"SHR security labels: {exc.message}")
            return
        missing = [code for code in ("R", "PSY", "SUD") if code not in catalogue]
        if missing:
            self.fail(f"SHR security labels: {', '.join(missing)} not in DHA's catalogue")
        else:
            self.ok(f"SHR security labels: {len(catalogue)} codes, including R, PSY and SUD")

    def _client(self, branches, id_type, id_number):
        try:
            record = registries.search_client(None, id_type, id_number)
        except registries.RegistryError as exc:
            self.fail(f"Client Registry: {exc.message}")
            return
        if not record:
            self.fail("Client Registry: no match for that test identifier")
            return
        self.ok("Client Registry: match found")
        self.stdout.write("     " + repr(shape(record)))
        branch = next((b for b in branches if b.sha_claims_enabled), None)
        if branch is None:
            self.warn("No SHA-enabled branch: eligibility and benefits not checked.")
            return
        for path, params, kind in (
            (
                "/patients/eligibility",
                {"identification_type": "ClientRegistry ID", "identification_number": record["id"]},
                "MEMBER_VERIFICATION",
            ),
            (
                "/patients/benefits/interventions",
                {"patient_id": record["id"], "page_size": "5"},
                "BENEFITS_LOOKUP",
            ),
        ):
            try:
                body = hie_api.call(
                    "GET", path, transaction_type=kind, branch=branch, params=params
                )
            except (hie_api.HieError, hie_api.HieNotConfigured) as exc:
                message = exc.describe() if isinstance(exc, hie_api.HieError) else str(exc)
                self.fail(f"{path}: {message}")
                continue
            self.ok(path)
            self.stdout.write("     " + repr(shape(body)))
            if path == "/patients/eligibility":
                statuses = coverage_statuses(body)
                configured = list(getattr(settings, "SHA_ACTIVE_COVERAGE_STATUSES", []))
                self.stdout.write(
                    f"     coverage statuses seen: {statuses or 'none'}; "
                    f"SHA_ACTIVE_COVERAGE_STATUSES: {configured or 'not set'}"
                )
                if not configured:
                    self.warn(
                        "SHA_ACTIVE_COVERAGE_STATUSES is empty, so no member is treated as "
                        "covered (hie_spec/SOURCE.md gap 3). Set it from the values above once "
                        "DHA confirms which mean active cover."
                    )
