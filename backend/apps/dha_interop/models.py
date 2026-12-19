import uuid

from django.db import models
from django.utils import timezone

from apps.tenancy.models import TenantScopedModel

# docs/06-DATA-MODEL.md §6.6 — global terminology catalogs, not tenant-scoped
# (every org searches the same ICD-11/LOINC/drug index).


class IcdCodeIndex(models.Model):
    """
    ICD-11 MMS, loaded from WHO's release file (`icd11_import.py`). A row with
    no `release` came from the old illustrative stub list and was never in a
    WHO release; it can't be chosen for a new diagnosis. A row with
    `retired_release` was in an earlier release but not in that one.
    """

    # code IS the primary key — the natural, human-meaningful lookup key
    # (diagnoses reference "6A70", not an opaque internal id).
    code = models.CharField(max_length=16, primary_key=True)
    # WHO's title for the code in `release`.
    description = models.CharField(max_length=500)
    release = models.CharField(max_length=7, blank=True, default="")
    retired_release = models.CharField(max_length=7, blank=True, default="")
    linearization_uri = models.CharField(max_length=200, blank=True, default="")
    chapter = models.CharField(max_length=2, blank=True, default="")
    is_leaf = models.BooleanField(default=False)
    is_residual = models.BooleanField(default=False)

    class Meta:
        ordering = ["code"]
        verbose_name = "ICD-11 code"
        verbose_name_plural = "ICD-11 codes"

    def __str__(self):
        return f"{self.code} — {self.description}"

    def diagnosis_problem(self):
        """Why this code can't be chosen for a new diagnosis, or "" if it can."""
        from .icd11_import import DIAGNOSIS_CHAPTERS

        if not self.release:
            return f"{self.code} is not in the WHO ICD-11 release loaded here."
        if self.retired_release:
            return (
                f"{self.code} is no longer in WHO ICD-11 (not in release {self.retired_release})."
            )
        if self.chapter not in DIAGNOSIS_CHAPTERS:
            return (
                f"{self.code} is in ICD-11 chapter {self.chapter}, whose codes are not used "
                "on their own as a diagnosis."
            )
        return ""


class LoincCodeIndex(models.Model):
    code = models.CharField(max_length=16, primary_key=True)
    description = models.CharField(max_length=500)

    class Meta:
        ordering = ["code"]
        verbose_name = "LOINC code"
        verbose_name_plural = "LOINC codes"

    def __str__(self):
        return f"{self.code} — {self.description}"


class NationalDrugIndex(models.Model):
    """
    The medicines that can be prescribed, stocked and named as an allergy.

    - PRODUCT: a Kenya Core `generic-products-cs` concept (e.g. "Fluoxetine 20 mg
      Oral Capsule"), loaded from the vendored package (dha_interop 0010).
    - INGREDIENT: a Kenya Core `active-components-cs` concept (e.g. "Fluoxetine").
      Allergies are coded by ingredient (Kenya Core AllergyIntolerance.code is
      bound to it); a medicine with no product code is prescribed by ingredient.
    - LOCAL: an entry that did not come from Kenya Core. Kept because signed
      prescriptions and stock point at it; never matched to a national code by
      name. Emitted only under our own `urn:citramac:` system.
    """

    KIND_PRODUCT = "PRODUCT"
    KIND_INGREDIENT = "INGREDIENT"
    KIND_LOCAL = "LOCAL"
    KIND_CHOICES = [
        (KIND_PRODUCT, "National product (Kenya Core)"),
        (KIND_INGREDIENT, "National ingredient (Kenya Core)"),
        (KIND_LOCAL, "Local entry, not nationally coded"),
    ]

    code = models.CharField(max_length=32, primary_key=True)
    generic_name = models.CharField(max_length=255)
    form = models.CharField(max_length=100, blank=True)
    strength = models.CharField(max_length=100, blank=True)
    kind = models.CharField(max_length=12, choices=KIND_CHOICES, default=KIND_LOCAL)
    # The Kenya Core CodeSystem canonical and version the code came from; blank for LOCAL.
    code_system = models.CharField(max_length=200, blank=True)
    code_system_version = models.CharField(max_length=20, blank=True)

    class Meta:
        ordering = ["generic_name"]
        verbose_name = "national drug index entry"

    def __str__(self):
        parts = [self.generic_name, self.strength, f"({self.form})" if self.form else ""]
        return " ".join(p for p in parts if p)

    @property
    def is_national(self):
        return self.kind != self.KIND_LOCAL and bool(self.code_system)


class ShaTransactionLog(models.Model):
    """
    Every call to the DHA HIE middleware (apps.dha_interop.hie_api.call),
    logged whatever the outcome — SHA and SHR transactions are financial or
    medical, never fire-and-forget. Request bodies are stored with OTPs,
    secrets and file contents redacted. Not tenant-scoped via
    TenantScopedModel (kept simple like AuditLogEntry) but carries
    organization_id for filtering; platform-level calls (the Super Admin
    connection test) carry no organisation.
    """

    TRANSACTION_TYPE_CHOICES = [
        ("CONNECTION_TEST", "Connection test"),
        ("FACILITY_LOOKUP", "Facility Registry lookup"),
        ("CLIENT_LOOKUP", "Client Registry lookup"),
        ("PRACTITIONER_LOOKUP", "Health Worker Registry lookup"),
        ("MEMBER_VERIFICATION", "SHA eligibility check"),
        ("BENEFITS_LOOKUP", "SHA benefits / interventions lookup"),
        ("CLAIM_CONSENT", "Claim consent (OTP / biometrics)"),
        ("CLAIM_VISIT", "Claim visit"),
        ("E_CLAIM", "E-claim"),
        ("PRE_AUTHORIZATION", "Pre-authorisation"),
        ("CALLBACK_REGISTRATION", "Status callback registration"),
        ("REMITTANCE", "Remittance"),
        ("SHR_CONSENT", "Shared Health Record consent"),
        ("SHR_BUNDLE", "Shared Health Record bundle"),
        ("SHR_LABELS", "Shared Health Record security labels"),
    ]
    STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("SUCCESS", "Success"),
        ("FAILED", "Failed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization_id = models.UUIDField(db_index=True, null=True, blank=True)
    branch_id = models.UUIDField(null=True, blank=True)
    transaction_type = models.CharField(max_length=32, choices=TRANSACTION_TYPE_CHOICES)
    method = models.CharField(max_length=8, blank=True)
    endpoint = models.CharField(max_length=255, blank=True)
    request_payload = models.JSONField(default=dict, blank=True)
    response_payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="PENDING")
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    # The middleware's trace id — "quote it when reporting an issue".
    trace_id = models.CharField(max_length=64, blank=True)
    error_detail = models.TextField(blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    retry_count = models.PositiveSmallIntegerField(default=0)
    # Who made the call and in which request (the X-Request-ID the API returns,
    # also on the audit entries the same request wrote). Empty for scheduled
    # work (the SHR outbox, Celery) and the connection test run by the system.
    actor_user_id = models.UUIDField(null=True, blank=True)
    request_id = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # The DHA service each call belongs to, for the log's filters.
    SERVICES = {
        "AUTH": ("Authentication", ["CONNECTION_TEST"]),
        "FACILITY_REGISTRY": ("Facility Registry", ["FACILITY_LOOKUP"]),
        "CLIENT_REGISTRY": ("Client Registry", ["CLIENT_LOOKUP"]),
        "HEALTH_WORKER_REGISTRY": ("Health Worker Registry", ["PRACTITIONER_LOOKUP"]),
        "ELIGIBILITY": ("SHA eligibility and benefits", ["MEMBER_VERIFICATION", "BENEFITS_LOOKUP"]),
        "ECLAIMS": (
            "SHA e-claims and pre-authorisation",
            ["CLAIM_CONSENT", "CLAIM_VISIT", "E_CLAIM", "PRE_AUTHORIZATION", "REMITTANCE"],
        ),
        "CALLBACKS": ("Status callback registration", ["CALLBACK_REGISTRATION"]),
        "SHR": ("Shared Health Record", ["SHR_CONSENT", "SHR_BUNDLE", "SHR_LABELS"]),
    }

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["-created_at"], name="sha_txlog_created"),
            models.Index(fields=["transaction_type", "-created_at"], name="sha_txlog_type_created"),
            models.Index(fields=["organization_id", "-created_at"], name="sha_txlog_org_created"),
        ]

    @classmethod
    def service_of(cls, transaction_type):
        for key, (_, types) in cls.SERVICES.items():
            if transaction_type in types:
                return key
        return ""

    def __str__(self):
        return f"{self.transaction_type} [{self.status}] {self.created_at:%Y-%m-%d %H:%M}"


class ShaCallbackEvent(models.Model):
    """
    A status callback POSTed by the HIE (claims__guides__status-callbacks.md).
    Written durably before the 2xx acknowledgement and applied afterwards
    ("acknowledge as soon as you have durably accepted the payload"). Two
    deliveries are the same event when they share subject_guid + to_state
    (+ entity_type, whose state vocabularies differ) — the unique constraint
    makes a redelivery a no-op. Not tenant-scoped: the organisation is only
    known once facility_fr_code resolves to a branch.
    """

    ENTITY_CHOICES = [
        ("claim", "Claim"),
        ("preauth", "Pre-authorisation"),
        ("authorization", "Authorisation"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    entity_type = models.CharField(max_length=16, choices=ENTITY_CHOICES)
    subject_guid = models.CharField(max_length=64)
    from_state = models.CharField(max_length=64, blank=True)
    to_state = models.CharField(max_length=64)
    facility_fr_code = models.CharField(max_length=64, blank=True)
    consent_token = models.CharField(max_length=64, blank=True)
    provider_claim_no = models.CharField(max_length=64, blank=True)
    payload = models.JSONField(default=dict)
    occurred_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    organization_id = models.UUIDField(null=True, blank=True, db_index=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    # Why it could not be applied (unknown visit, from_state mismatch, …).
    outcome = models.TextField(blank=True)
    # Failed tries to apply it (the re-read from the HIE failed); it is retried
    # until sha_callbacks.MAX_ATTEMPTS, then recorded as given up.
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["-received_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["entity_type", "subject_guid", "to_state"],
                name="unique_sha_callback_event",
            )
        ]

    def __str__(self):
        return f"{self.entity_type} {self.subject_guid}: {self.from_state} → {self.to_state}"


class ShaCallbackRegistration(models.Model):
    """
    What CITRAMAC registered with the HIE for one facility and one entity type
    (claims__process__callbacks__manageCallbackEndpoints.md: "Keep the
    endpoint_id and operation_id. They are the only way to reach a paused or
    misconfigured record"). A facility holds at most one endpoint per entity
    type, each with at most one status_changed operation, so registering again
    repairs these records in place rather than creating new ones.

    The callback URL carries the secret path token, so only its SHA-256 is
    kept, to tell whether the HIE still posts to the current address.
    Platform-level, like the other HIE logs: no RLS.
    """

    ENTITY_CHOICES = [
        ("claim", "Claim"),
        ("preauth", "Pre-authorisation"),
        ("authorization", "Authorisation"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization_id = models.UUIDField(db_index=True)
    branch = models.ForeignKey("tenancy.Branch", on_delete=models.CASCADE, related_name="+")
    entity_type = models.CharField(max_length=16, choices=ENTITY_CHOICES)
    endpoint_id = models.CharField(max_length=64, blank=True)
    operation_id = models.CharField(max_length=64, blank=True)
    base_url_sha256 = models.CharField(max_length=64, blank=True)
    environment = models.CharField(max_length=12, blank=True)
    registered_at = models.DateTimeField(null=True, blank=True)
    # The last read-back (GET /tenants/{fr}/endpoints) and what it found wrong.
    checked_at = models.DateTimeField(null=True, blank=True)
    healthy = models.BooleanField(null=True, blank=True)
    problems = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["branch_id", "entity_type"]
        constraints = [
            models.UniqueConstraint(
                fields=["branch", "entity_type"], name="unique_sha_callback_registration"
            )
        ]

    def __str__(self):
        return f"{self.entity_type} callbacks for branch {self.branch_id}"


class ShaRemittanceStatement(models.Model):
    """
    A remittance list (or one remittance's paid claims) fetched from the HIE,
    kept verbatim. VERIFY: the response fields are unpublished
    (hie_spec/SOURCE.md gap 2), so statements are shown to finance as
    received and NOT auto-matched to claims; finance posts each remittance
    against its claim as before.
    """

    KIND_CHOICES = [("REMITTANCES", "Remittances"), ("PAID_CLAIMS", "Claims paid by remittance")]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization_id = models.UUIDField(db_index=True)
    branch_id = models.UUIDField()
    kind = models.CharField(max_length=12, choices=KIND_CHOICES)
    bank_reference = models.CharField(max_length=100, blank=True)
    body = models.JSONField(default=dict)
    fetched_at = models.DateTimeField(auto_now_add=True)
    fetched_by_id = models.UUIDField(null=True, blank=True)

    class Meta:
        ordering = ["-fetched_at"]


class FhirResourceCache(models.Model):
    """
    Locally cached FHIR resources fetched/pushed to the HIE — docs/06-DATA-MODEL.md
    §6.6, docs/08-DHA-SHA-INTEGRATION.md §8.1's offline-resilience + audit
    requirement. Not tenant-scoped via TenantScopedModel (kept simple like
    ShaTransactionLog) but carries organization_id for filtering.
    """

    DIRECTION_CHOICES = [("OUTBOUND", "Outbound"), ("INBOUND", "Inbound")]
    STATUS_CHOICES = [
        ("CACHED", "Cached (not yet transmitted)"),
        ("SENT", "Sent"),
        ("RECEIVED", "Received"),
        ("RETRY", "Failed temporarily — will retry"),
        ("REJECTED", "Rejected by the HIE — needs correction"),
        ("FAILED", "Failed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization_id = models.UUIDField(db_index=True)
    resource_type = models.CharField(max_length=64, help_text="e.g. Bundle, Composition")
    direction = models.CharField(max_length=16, choices=DIRECTION_CHOICES)
    fhir_json = models.JSONField()
    related_object_type = models.CharField(max_length=100, blank=True)
    related_object_id = models.UUIDField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="CACHED")
    transmission_detail = models.TextField(blank=True)
    # Outbox behaviour (guide.md §4 "Fail safely"). `idempotency_key` is the
    # stable business identifier that makes enqueue and retry safe;
    # `retry_safe` is true only when a repeat send cannot create a duplicate
    # (an update-as-create PUT by id) — otherwise a timeout is never retried blind.
    idempotency_key = models.CharField(max_length=200, blank=True)
    retry_safe = models.BooleanField(default=False)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True, db_index=True)
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    # OperationOutcome issues, as [{severity, code, expression, diagnostics}],
    # so whoever can fix the data sees which field to correct.
    issues = models.JSONField(default=list, blank=True)
    # SHR processing is asynchronous: an accepted bundle is queued, not yet
    # stored. Set when every resource in it was found by a read-back
    # (GET /shr/patient-records?_id=…), as sharedhealthrecord.openapi.json advises.
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization_id", "idempotency_key"],
                name="unique_fhir_outbox_idempotency_key",
                condition=~models.Q(idempotency_key=""),
            ),
        ]

    def __str__(self):
        timestamp = self.created_at.strftime("%Y-%m-%d %H:%M")
        return f"{self.resource_type} [{self.direction}/{self.status}] {timestamp}"


class TerminologySyncRun(models.Model):
    """
    Record of each terminology load. ICD-11 is loaded from WHO's release file
    (`icd11_import.py`, `manage.py import_icd11`); each import is one row with
    the release and the file's SHA-256. LOINC and the drug index have no
    verified source yet.
    """

    SOURCE_CHOICES = [
        ("ICD11", "ICD-11 (WHO)"),
        ("LOINC", "LOINC"),
        ("NATIONAL_DRUG_INDEX", "National Drug Index"),
    ]
    STATUS_CHOICES = [
        ("SUCCESS", "Success"),
        ("FAILED", "Failed"),
        ("SKIPPED_NOT_CONFIGURED", "Skipped — source not configured"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.CharField(max_length=32, choices=SOURCE_CHOICES)
    status = models.CharField(max_length=32, choices=STATUS_CHOICES)
    records_synced = models.PositiveIntegerField(default=0)
    # WHO's release id (ICD-11, e.g. "2026-01") and the source file's hash.
    release = models.CharField(max_length=16, blank=True, default="")
    source_sha256 = models.CharField(max_length=64, blank=True, default="")
    detail = models.TextField(blank=True)
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.get_source_display()} sync [{self.status}] {self.started_at:%Y-%m-%d %H:%M}"


class ShrConsent(TenantScopedModel):
    """
    One patient-consent visit on the national Shared Health Record
    (hie_spec/guides/sharedHealthRecord__gettingStarted__intro.md): requested,
    then approved or refused by the patient's OTP, then closed. The consent
    token is per visit and per patient; it is stored encrypted and never
    reused across visits. A refusal is recorded upstream, not dropped.
    """

    STATUS_PENDING = "PENDING"
    STATUS_APPROVED = "APPROVED"
    STATUS_REJECTED = "REJECTED"
    STATUS_CLOSING = "CLOSING"
    STATUS_CLOSED = "CLOSED"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Awaiting the patient's OTP"),
        (STATUS_APPROVED, "Approved — visit open"),
        (STATUS_REJECTED, "Refused by the patient"),
        (STATUS_CLOSING, "Closing — awaiting the closure OTP"),
        (STATUS_CLOSED, "Closed"),
    ]
    VISIT_TYPE_CHOICES = [("OP", "Outpatient"), ("IP", "Inpatient")]
    # The enum published on POST /shr/consents representative_relationship.
    RELATIONSHIP_CHOICES = [
        ("Healthcare Proxy", "Healthcare proxy"),
        ("Sibling", "Sibling"),
        ("Principal", "Principal"),
        ("Other", "Other"),
    ]

    patient = models.ForeignKey(
        "client_registry.Patient", on_delete=models.PROTECT, related_name="shr_consents"
    )
    branch = models.ForeignKey("tenancy.Branch", on_delete=models.PROTECT, related_name="+")
    episode = models.ForeignKey(
        "care_pathway.EpisodeOfCare", on_delete=models.PROTECT, related_name="shr_consents"
    )
    cr_id = models.CharField(max_length=64)
    visit_type = models.CharField(max_length=2, choices=VISIT_TYPE_CHOICES)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING)
    consent_id = models.CharField(max_length=64, blank=True)
    otp_record = models.CharField(max_length=128, blank=True)
    visit_id = models.CharField(max_length=64, blank=True)
    consent_token_encrypted = models.TextField(blank=True)
    emergency = models.BooleanField(default=False)
    incapacity_reason = models.CharField(max_length=255, blank=True)
    representative_cr_id = models.CharField(max_length=64, blank=True)
    representative_relationship = models.CharField(
        max_length=20, choices=RELATIONSHIP_CHOICES, blank=True
    )
    rejection_reason = models.CharField(max_length=255, blank=True)
    requested_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    detail = models.CharField(max_length=255, blank=True)

    class Meta(TenantScopedModel.Meta):
        ordering = ["-created_at"]

    def __str__(self):
        return f"SHR consent {self.cr_id} [{self.status}]"
