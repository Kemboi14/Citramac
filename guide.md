# Project standing rules — FHIR R4 conformance

### 1. The contract

FHIR R4, version **4.0.1**, is the data contract for this system. It is not an export format
bolted on at the end; it is the definition of what our clinical data *is*. Where an internal
representation and FHIR disagree, FHIR wins unless I explicitly say otherwise in writing.

Pin 4.0.1 everywhere: in the CapabilityStatement, in the validator, in every client library.
Never mix R4, R4B and R5 artefacts in the same codebase. Treat a version bump as a project,
not a dependency upgrade.

This is a mental health / addiction treatment platform. Clinical safety and confidentiality
outrank delivery speed in every trade-off.

### 2. Conformance is a ladder — we are targeting the top rung

1. JSON that merely looks like FHIR — unacceptable
2. Valid R4 that passes the base schema — necessary, nowhere near sufficient
3. Conforms to a StructureDefinition that fixes cardinality and binds ValueSets
4. Conforms to the published implementation guide, proven by an automated validator run

Only rung 4 counts as done. Base R4 makes almost every element optional, so a nearly empty
resource validates. Assume nothing is enforced until we have profiled it.

### 3. Definition of done for any clinical feature

No clinical feature is complete until all eight hold. Refuse to mark work done otherwise,
and say which item is outstanding.

1. **Named resource** — the feature's output maps to a specific R4 resource, written down
2. **Profile written** — a StructureDefinition states cardinality, bound ValueSets, and any
   extension genuinely needed
3. **Every clinical field coded** — no free text where a code system exists; bound via a
   terminology `$expand`, never a hard-coded list
4. **Subject, performer, time, provenance** — every clinical assertion answers: about whom,
   by whom, when, on whose authority
5. **Validator green in CI** — sample payloads pass the FHIR validator against our profiles
   on every build; a profile violation fails the build
6. **Sensitivity decided** — confidentiality label and consent behaviour agreed before the
   first record is captured
7. **Reversibility checked** — state what a later correction would cost; if it means
   re-authoring signed clinical records, it is P0 and must be fixed now
8. **Examples published** — at least three realistic instances in the repo, including one
   edge case and one refusal or omission

### 4. Mandatory architectural patterns

**EpisodeOfCare is the clinical spine.** Every encounter, observation, note, score and
session hangs off an episode via `Encounter.episodeOfCare`. An episode is an organisational
container only — client, service, start date, coordinator, presenting problems, state — and
carries no clinical content. `statusHistory` is populated on every state change, because the
`waitlist → active` timestamp is the only record of waiting time and is unrecoverable later.
Never treat EpisodeOfCare as a synonym for an inpatient admission; an admission is an
`Encounter` with `class=IMP` that happens *inside* an episode.

**One shared resource store, many views.** Modules are views over the same store, not owners
of private tables. Psychiatry, nursing and psychotherapy all write `Observation`,
`Condition`, `MedicationRequest`. Discipline is expressed as `Encounter.participant` and
`Observation.performer` — never as a duplicate schema. If a clinical concept appears in two
places in the UI (the MSE does), it is one profile and one store.

**Per-subject separation of multi-party sessions.** `Encounter.subject` is 1..1. A group or
family session is n encounters sharing an Appointment, a Group and a facilitator, with each
participant's clinical record standing alone. Never a single shared note. This is a
confidentiality requirement, not a modelling preference: a lawful disclosure about one
participant must not disclose the others' therapy, and it is unfixable after the fact.

**Identifiers are sliced, never overwritten.** `Patient.identifier` repeats. Carry the local
UHID, the national ID, the payer number and the registry identifier side by side, each with
its own `system` URI. Generate a local business identifier before the first network call so
records are addressable and idempotent offline. This is a multi-branch deployment: a local
number cannot reconcile a person across sites.

**Terminology is served, not compiled.** Every clinical drop-down is bound to a ValueSet and
populated from a terminology server, cached. Revising a code set must be a configuration
change, not a release.

**Provenance and audit on everything clinical.** `Provenance` on every assertion,
`AuditEvent` on every access to a psychiatric record. In mental health this is the control
that makes the record safe to keep at all.

**Consent and sensitivity before capture.** `Consent` records what was permitted, to whom,
for what purpose, until when. Security labels allow a psychiatric note to be withheld while
the rest of the record flows. Design this before data exists, never after.

**Fail safely.** Idempotent writes via stable business identifiers plus conditional create.
Parse `OperationOutcome` and surface `issue.expression` to whoever can fix it. A durable
local outbox queue so clinical work never blocks on the network. Explicit, logged degradation
when a dependency is unreachable — never silent success.

### 5. Forbidden without my explicit written approval

- Inventing an extension before searching the base spec, the relevant IGs and the registry
- Repurposing an unrelated element because the one we want is missing
- `modifierExtension` where a plain `extension` is meant
- Storing a coded clinical concept as free text "for now"
- Clinical content on `EpisodeOfCare`, or care-plan content on it
- A second store for the same clinical concept
- Blind retries on timeout without a stable identifier
- `localStorage` or any browser storage for clinical data
- A new resource type for a concept FHIR has no analogue for — keep it local and document why
  (clinical supervision is the known example: it is workforce management, not patient data)

### 6. Verification discipline — this one is absolute

Do not invent, guess or reconstruct from memory any of the following. If you need one and do
not have it from a source in this repository or one I have given you, stop and mark it
`VERIFY:` with what you need and where to get it.

- LOINC, SNOMED CT, ICD-11 or ICD-10 codes
- Canonical URLs for profiles, extensions, ValueSets or CodeSystems
- Identifier `system` URIs
- Implementation-guide version numbers or publication status
- National programme endpoints, payload requirements, tariff or fund codes
- Statutory citations, Act numbers or regulatory deadlines

A plausible-looking wrong code is worse than a blocked task: it validates, ships, and fails
silently in a clinical setting. Never pad a gap with something that looks right.

### 7. How to work with me

- Challenge a design that violates these rules, even mid-task. Say which rule and why.
- If a request cannot be done conformantly, say so and propose the conformant alternative
  rather than shipping rung-2 work quietly.
- Before implementing any clinical feature, state the resource mapping and wait for my
  confirmation. One line is enough: resource, profile, terminology binding, where it hangs.
- Flag reversibility explicitly. "This is cheap to change later" and "this requires
  re-authoring signed records" are the two answers I need to hear.
- Prefer adopting a published implementation guide over authoring our own profile. Tell me
  which guide and which part of it.
- No partial implementations, no `// TODO` placeholders, no scaffolding I did not ask for.

### 8. Reference sources

Resolve every specification detail against the publisher, not against recall:

- FHIR R4 base spec — `hl7.org/fhir/R4/`
- RESTful API — `hl7.org/fhir/R4/http.html`
- Search — `hl7.org/fhir/R4/search.html`
- Bundles and transactions — `hl7.org/fhir/R4/bundle.html`
- Profiling and conformance — `hl7.org/fhir/R4/profiling.html`
- Terminology module — `hl7.org/fhir/R4/terminology-module.html`
- Structured Data Capture (assessments) — `hl7.org/fhir/uv/sdc/`
- Data Segmentation for Privacy (sensitivity) — `hl7.org/fhir/uv/security-label-ds4p/`
- International Patient Summary — `hl7.org/fhir/uv/ips/`
- SMART App Launch (auth) — `hl7.org/fhir/smart-app-launch/`
- Terminology browsers — `icd.who.int/browse11`, `browser.ihtsdotools.org`, `loinc.org`
- The national implementation guide supplied by the regulator — the only binding source here

Canonical URLs and version numbers change between ballots. Confirm before citing.

## Amendments

### Current state (kept up to date; the dated entries below are the record)

Amendments are in date order. A later one can close, narrow or reverse an earlier one; where it
does, the earlier entry carries an italic pointer. Read the latest entry on a topic before acting.

**Conformance in CI** (`.github/workflows/ci.yml`, both steps cannot be skipped):
- "FHIR R4 4.0.1 conformance validator": every `FhirR4Conformance*` test in 16 files (dha_interop
  tests / hie / icd11 / terminology, care_pathway fhir examples / registration hie / clinical report /
  psychotherapy fhir / group fhir / drawn signatures / medication orders, sysadmin_audit,
  mhp_program nacada, documents consent signatures, pharmacy drug coding, moh_reporting).
- "Kenya Core IG validation": HL7's validator 6.10.4 (pinned by checksum) on every
  `apps/*/fhir_examples/*.json` (62 on 2026-12-07) against base R4 4.0.1, Kenya Core 1.0.0 and
  `care_pathway/fhir_profiles`. Add a new test file to the first step's list when you add one.

**Migration numbers.** Merged branches left duplicate numbers (`care_pathway` 0068, 0069, 0071,
0072, 0073; `ipd_ward` 0011). Cite a migration by its full file name when its number is shared.

**Waiting on the owner or an outside party** (each detailed in its dated entry):
- DHA / HIE (2026-10-23): confirm `hie_spec/SOURCE.md` VERIFY list against UAT; report the Kenya
  Core Condition binding defect; DHA's FHIR server reporting 4.3.0; a destination FR code for
  referrals; Form HMIS 4 certification. Check the SHA / HIE disclosure audit for the five wrong
  stub ICD-11 codes (2026-11-10). UAT checklist workflows not built yet, and the coverage-status
  vocabulary to confirm with `dha_uat_probe` against the sandbox (2026-12-19).
- Terminology: SNOMED CT needs an MLDS licence; the LOINC Table File needs the owner's loinc.org
  download (2026-11-30, 2026-12-02); NACADA's NDO indicator codes and XLS templates (2026-11-03,
  2026-11-30); MOH templates, ICD-11 → 705 mapping and "new attendance" definition with the county
  HRIO (2026-12-04).
- Legal counsel: drawn, witnessed e-signatures for consents, statutory applications, notices and
  AMA acknowledgements; ISO-ASTM E1762 codes (2026-11-13, 2026-11-26). Regulators and their
  identifier systems per role (2026-11-05). SBAR handover practice with the nursing lead (2026-11-27).
- Clinical / product decisions: nursing shift notes into ProgressNote and the legacy free-text
  legal fields on pre-2026-10-22 admissions (2026-11-06, 2026-11-18); renewal of involuntary status
  and the rights text (2026-11-18); whether an admission needs a signed triage (2026-11-23);
  psychotherapy content in the full client report (2026-11-16); patient-level spreadsheet exports
  (2026-11-30); stock in transit and second-person approval on stock adjustments (2026-11-30); the
  24-hour dispense-reversal limit, clinicians reading the billing tab, role checks on pharmacy
  reads, requiring `client_request_id` on every dispense, and HIE log / audit rows written before
  2026-12-03 that hold ID numbers (2026-12-03); platform-team roles other than Super Admin in the
  console (2026-11-03).
- Code clean-up decisions (2026-12-07): remount `ClientRegistryLookup.tsx` (no screen does the
  Client Registry lookup SHA needs since 2026-11-26), or delete it; whether the v3/v4 triage forms
  can go once ended-unsigned drafts are shown through the summary view.
- Clinical (2026-12-07): whether a dose or dispense against an allergy recorded after the order
  should be blocked outright rather than allowed with a reason.
- 2026-12-23: every order in force on a discharge line; the real time of a late-charted dose;
  all-branch HIE checks as a background job; what "Care team" means; the preview's
  `attachment_type` to confirm in UAT.

### 2026-09-18 — documented exception to §1: `fhir.resources.R4B` for construction

§1 says: "Never mix R4, R4B and R5 artefacts in the same codebase." At the time this file was
written, `apps/dha_interop/fhir_mapper.py` already constructed every FHIR resource via
`fhir.resources.R4B` — a real, pre-existing violation, not a new one introduced here.

Verified (not assumed) before resolving this: no maintained release of the `fhir.resources`
library has a true-R4-4.0.1 default namespace to switch to. Its default namespace is R4B as
of 6.2.x+ and R5 as of 7.x+; only `fhir.resources<=5.1.1` (a ~5-year-old release, `Release:
R4, Version: 4.0.1`) still defaults to real R4, and no version at or after 6.2 ships an `R4`
subpackage at all — R4B/R5/STU3/DSTU2 are the only namespaces available in anything current.

Resolution, chosen by the project owner over the alternative of downgrading the dependency:

- `fhir_mapper.py` keeps constructing resources via `fhir.resources.R4B` — the only
  maintained option — for the resource types/fields it actually populates (Patient,
  Condition, MedicationRequest, Observation, Composition, Encounter, Consent,
  RiskAssessment, Bundle/BundleEntry).
- The pinned contract itself is unchanged: **R4 4.0.1**, not R4B. Conformance is verified
  independently of the construction library by `apps/dha_interop/fhir_validation/`, which
  checks the constructed JSON against HL7's own vendored R4 4.0.1 JSON Schema
  (`fhir_validation/schemas/fhir.schema.json`, provenance in `schemas/SOURCE.md`) — not
  against `fhir.resources`' own R4B schema. That schema's `additionalProperties: false`
  means an R4B-only shape the mapper might someday produce fails this check even though
  `fhir.resources.R4B` itself would happily construct it.
- This check is wired into CI as a named, non-skippable step ("FHIR R4 4.0.1 conformance
  validator") in `.github/workflows/ci.yml`, backed by
  `apps/dha_interop/tests.py::FhirR4ConformanceTests`.
- Scope of this pass was CI validator gate only (rung 2 — base R4 4.0.1 schema validity), not
  the full rung-3/4 build-out (StructureDefinition profiles, ValueSet bindings, a published
  implementation guide) — no real national IG exists yet for this system to conform to. See
  `apps/dha_interop/fhir_validation/validator.py`'s module docstring.
  *Superseded 2026-10-23: Kenya Core 1.0.0 is vendored and HL7's validator runs at rung 4.*

If `fhir_mapper.py` ever needs a field/shape that only exists in R4B and not R4, that is the
trigger to revisit this exception — it will show up as a CI failure, not silently.

### 2026-09-29 — §4 "durable local outbox" vs §5 "no browser storage for clinical data"

These two rules can't both be met by a browser client: the only durable storage a web page
has is browser storage. The offline clinical queue (`frontend/src/lib/offlineQueue.ts`,
Triage vitals and SOAP notes) previously used `localStorage` — a live §5 violation.

Resolution, chosen by the project owner over encrypted IndexedDB (which would have needed a
§5 exception): **§5 wins**. The queue is held in page memory only. It survives a network drop
but not closing or reloading the tab; the browser warns before unload while entries are
pending, the offline banner tells the clinician to keep the tab open, and each entry records
its author so a later sign-in on the same tab can't push someone else's notes. Anything the old
version left in `localStorage` is moved into memory once and the keys are removed.

§4's durable outbox therefore holds on the server side only (e.g. notification deliveries,
`apps/notifications` `NotificationDelivery`), not in the browser. Revisit if a native/desktop
client is ever built, where durable encrypted local storage outside the browser is possible.
*Superseded 2026-11-06: the in-memory queue was removed with the v3 screens that used it.*

### 2026-10-21 — spec documents and mockups removed; strict R4 for incoming designs

On the project owner's instruction, `docs/` (the numbered specification, the master prompt,
the DPIA, the DHA certification readiness notes, the on-call runbook), `mockups/` and
`SPEC-README.md` were deleted. Updated mockups will replace them. Everything removed is still
in git at `f80b45b`; code comments that cite `docs/NN-…` sections can be read with
`git show f80b45b:docs/<file>`. This file is now the only standing specification in the repo.

How new mockups are to be built — this applies the rules above, it does not relax them:

1. "v4", "V4" or any revision label on a mockup is a design version. The data contract is
   and stays **FHIR R4 4.0.1** (§1).
2. Before building any screen from a mockup, state for each piece of clinical data it shows:
   R4 resource, profile (a published IG's where one fits, §7), ValueSet binding, and where it
   hangs off `EpisodeOfCare` — then wait for confirmation (§3, §7).
3. A mockup field with no R4 home is raised, never stored in a repurposed element, an
   invented extension or a private table (§5).
4. A mockup that changes how already-signed records are captured or shown must state its
   reversibility cost (§3 item 7).

The CI conformance step now runs every `FhirR4Conformance*` test in
`apps/dha_interop/tests.py`, `apps/care_pathway/test_fhir_examples.py`,
`apps/care_pathway/test_registration_hie.py` and `apps/sysadmin_audit/tests.py` — including
the published examples for registration, triage, referral, admission, client history,
discharge and AuditEvent. AuditEvent is a read-time view of the append-only
`sysadmin_audit.AuditLogEntry` trail, not a second store.

Open §5 item (*closed 2026-11-06: one note store*), awaiting the owner's decision: clinical notes have two stores —
`clinical_encounter.SoapNote` (written by the offline queue and v3 encounter screen) and
`care_pathway.ProgressNote` (v4). Consolidating them means migrating signed notes, so it is a
§3 item 7 question, not a refactor.

### 2026-10-23 — DHA HIE integration; the national IG now exists

Built on the project owner's instruction ("build everything"): one transport for DHA's Health
Information Exchange middleware (`apps/dha_interop/hie_api.py`), serving the registries, SHA
eligibility and e-claims, claim consent, status callbacks and the national Shared Health
Record. Every path, field and enum it uses is from DHA's published specifications, vendored
with hashes in `apps/dha_interop/hie_spec/` (`SOURCE.md` lists what DHA has *not* published —
production URL, remittance endpoints, the eligibility coverage-status vocabulary, the PUID
field — each left as configuration or `VERIFY:`, never guessed). Super Admin holds the
service-account credentials (DHA / SHA Integration, encrypted); every branch is named to the HIE
by its SHA FR code.

What this changes in the rules above:

1. **§8 — the regulator's IG exists.** Kenya Core 1.0.0 (`ke.fhir.core`, R4 4.0.1,
   canonical `https://fhir.dha.go.ke/core`) is vendored at
   `apps/dha_interop/fhir_validation/kenya_core/`. The 2026-09-18 amendment's "no real national
   IG exists yet" no longer holds. The SHR exporter (`apps/dha_interop/shr.py`) conforms to its
   Encounter / EpisodeOfCare / Condition profiles, and CI now runs HL7's official validator
   against them (rung 4) — see `.github/workflows/ci.yml` and `scripts/hl7_validator_gate.py`,
   which accepts exactly one documented defect *in the IG itself* (Condition.code bound to a
   CodeSystem URL). Patient identifier systems for National ID and SHA number now default to
   the Kenya Core slices; a test pins them to the package.
2. **The HIE outbox targets the SHR only.** DHA publishes no endpoint for pushing a Patient or a
   referral document; registration no longer queues a Patient (identity is reconciled by a
   Client Registry lookup the clerk confirms — an added, verified identifier slice), and a
   referral packet is recorded as not transmittable (no destination FR code is captured).
3. **SHA claims are billed against a consented visit.** The old signed-JSON `sha_gateway` /
   `signing` stub and the fabricated `seed_dha_sandbox_demo` cycle were removed. SHA's own
   decisions arrive by status callback (durably stored, de-duplicated, applied after the 2xx)
   or a status refresh; they are never typed in. Other payers have no connection and say so.
4. **Sending to the SHR is P0-irreversible (§3 item 7)** and is gated: an approved SHR consent
   for the visit, the client's explicit YES for general *and* mental-health sharing (and
   substance-use sharing whenever SUD content is involved), R + PSY (+ SUD) labels from DHA's
   catalogue on every resource, and conformance — or nothing is sent. Notes, trauma history,
   risk assessments, group content, legal status and psychotherapy encounters are never sent;
   observations, medications, allergies and referrals are omitted until a national code or
   destination is verified. Each send writes an `HIE_DISCLOSURE` audit entry.

Open items for the owner: confirm the VERIFY list in `hie_spec/SOURCE.md` against UAT (run
`python manage.py dha_uat_probe`); report the Kenya Core Condition binding defect to DHA; raise
with DHA that its public FHIR server reports 4.3.0 (R4B) while Kenya Core is R4; decide whether
referrals should capture a destination FR code; complete Form HMIS 4 certification (Digital
Health (HIM Procedures) Regulations 2025, regs 37–42).

### 2026-10-28 — Triage v5 (the triage developer specification) and the shared finding store

After QA, on the owner's confirmation: new triages use **v5** (`apps/care_pathway/triage_v5.py`,
`frontend/src/modules/care/triage/TriageFormV5.tsx`) — the "Comprehensive Triage & Initial Risk
Screen" specification's sections A–N on the v3 answer keys and value sets, keeping v4's vital signs /
EWS, waiting-area safety, overdose / duty-to-protect / GBV blocks and telephone call-back. Questions
v4 asked twice were removed. Signed v3 and v4 triages stay on the form and rules they were signed
with. The v5 rule set (`RULES_VERSION` "2026-10-28.1"), the coded per-substance "current
concern" list included, was approved for clinical use by the project owner on 2026-10-28.

§4 "one shared store" for findings: `ClinicalFinding` (`apps/care_pathway/findings.py`) holds one
versioned finding per client per domain. A signed v5 triage records it. Intake confirms it — in the
Section 3 risk register for carried risk items (written back when the intake is signed), in the
findings panel for the rest. Every change is a new version; nothing is overwritten. FHIR: each finding
is an `Observation` (local `urn:citramac:codesystem:clinical-finding` codes — VERIFY LOINC/SNOMED CT
before any are emitted), `derivedFrom` the triage QuestionnaireResponse, with `performer` = the source
(client / third party / clinician), and covered by the signature's Provenance. Reversibility: cheap.
The store is additive, and signed triage and intake records are unchanged. Like `ClinicalAlert`, a
finding follows the client and is not branch-scoped.

Rules 2026-10-28.2, approved by the owner the same day after a second QA pass: a critical
measurement (early-warning score at the urgent / emergency threshold, or hypoglycaemia) also
raises "Acute medical concern". An acute medical concern asks for the next step (managed here,
urgent medical review, psychiatric review, refer out) and whether the client arrived with a
referral. FHIR: the referral received is a `ServiceRequest` (requester = the referring facility)
with its note as a `DocumentReference`, and a referral out is a `ServiceRequest` plus a `Task`.
Both hang off the triage `Encounter` and are covered by the signature's `Provenance`. They are
never sent to the SHR. VERIFY: the FR-code identifier system and the referral-note LOINC type.
Until they are confirmed, both are carried as display text. Vital signs record when they were
measured and their source (`VitalSigns.recorded_at`, `.source`). Each section shows the alerts
and tools its answers have started (AUTO-TRIGGER); every raise and clear is a `TriageAutoTrigger`
audit entry. Reversibility: cheap. Everything is additive, and signed triages keep the rules
version they were signed under.

### 2026-10-29 — organisation-approved assessments; psychiatric review on withdrawal

On the project owner's instruction ("do as you recommend") after QA, rules `2026-10-29.1`:

1. **Approved assessments** (`apps/care_pathway/approved_assessments.py`, Org Admin → Clinical
   Assessments). Per organisation, append-only, audited. Approving names the clinical lead and needs
   the attestation. None is approved by default. *Trauma* (spec 6.1): trauma symptoms recommend PCL-5
   only once it is approved. Otherwise the tool shows "Not approved" and cannot be started or scored.
   *Benzodiazepine withdrawal* (spec item 9): the triage row "Sedatives" is now labelled
   "Benzodiazepines / sedatives" (code unchanged). Its withdrawal concern names the approved
   assessment, or says none is approved, and the withdrawal chart suggests only that one. CIWA-Ar can
   be approved for this use only behind an explicit confirmation, and is never the default.
   Configuration, not patient data, so it has no FHIR resource.
2. **Psychiatric review on withdrawal** (spec item 10, `psychiatric_review.py`). Withdrawal from any
   substance (a "withdrawal" concern, withdrawal symptoms, or recently stopped heavy use) at a signed
   v5 triage, or first at a signed intake, raises one review per triage encounter. It is a `CareTask`
   → FHIR `Task`, urgent for RED/ORANGE and routine otherwise. Opening the psychiatry review puts it
   in progress. It is completed only with a coded outcome (`psychiatric-review-outcome`), which goes
   in `Task.output`, with a `Provenance` for who recorded it. Every raise, start and outcome is
   audited. Examples: `fhir_examples/psychiatric-review-*.json`. VERIFY: a SNOMED CT code for the
   review. The Task code stays local until one is confirmed.

Reversibility: cheap. Everything is additive. Signed triages keep the rules version they were signed
under, and no signed record changes.

### 2026-11-02 — temporary record identified: merge, never a second record

From QA (George Langat): when an unidentified or unknown client's identity becomes known, update or
merge the temporary record; never leave a second, disconnected clinical record. Upgrade-in-place and
merge already existed. On the owner's instruction ("continue and deploy everything"), merges are now
safe to make:

1. **Permitted and reasoned.** A merge needs `records.identity.merge` (Front Desk, Records Officer and
   clinical staff by default, because anyone could merge before this; Org Admin always can) and a
   stated reason ("how do you know this is the same person?").
2. **Ledgered and reversible.** `client_registry.PatientMerge` (append-only) records who merged, when,
   why, and every row and identifier the merge moved, with each one's prior state. An Org Admin can
   reverse a merge (`PatientMergeReversal`, reason required). Every row the merge moved goes back;
   rows written on the client after the merge stay. Both actions write `IDENTITY_MERGE` /
   `IDENTITY_UNMERGE` audit entries on both records, mapped to AuditEvent action U.
3. **Signed records move with the merge.** Their content is unchanged; who they are about changes.
   That is the §3 item 7 case, so the ledger is what makes it reversible. Merges made before
   2026-11-02 have no ledger and cannot be reversed automatically.
4. **One record afterwards.** The merged stub is hidden from the registry list. Opening its id opens
   the client. A verified national identifier the client lacks (a Client Registry ID, say) stays
   active on them; everything else from the stub is kept as `use=old`.

FHIR: the stub is `Patient.active=false` with `link` replaced-by, and the client has `link` replaces.
A `Provenance` targets both, with the reason. VERIFY: a coded `Provenance.activity` for a merge;
until one is confirmed it stays text. Example: `dha_interop/fhir_examples/registration-merged-temporary-record.json`.
The ledger is identity administration, not clinical content, so it is not a second clinical store.

### 2026-11-03 — NACADA NDO report: counts only, emailed, MeasureReport

On the owner's decisions of 2026-11-03: the NACADA National Drug Observatory report is compiled per
branch (facility) and period by `apps/mhp_program/nacada_report.py`. NACADA's NDO template has not
been supplied, so the indicators are **facility-defined** from records the system already holds
(episodes, triage substances, admissions, closures, OAT, naloxone, waiting time), and the report says
so wherever it is shown or sent. Each report stores the snapshot and the `definition` it was compiled
with; it is never edited, and replacing the indicators with NACADA's list does not touch stored reports.

1. **Counts only, small numbers withheld.** No names, identifiers or free text. A count of 1–4 is
   stored and shown as "<5"; where a breakdown adds up to its total, the next-smallest row is
   withheld too; a median over 1–4 people is withheld. Suppression happens before the snapshot is
   stored, so nothing more identifying than what is shown can be sent.
2. **Sent by email, not an API.** NACADA publishes no submission endpoint. "Send to NACADA" emails
   the organisation's NACADA reporting address (set by an Org Admin), copying the sender as reply-to;
   "Send to myself" is a test copy. Both go through the `NotificationDelivery` outbox, so whether it
   went is the delivery's status, never assumed. Permission `reports.nacada.send` (Org Admin always),
   confirmation required, every send a `REPORT_SENT` audit entry and an append-only `NacadaReportSend`.
   OAT and naloxone records carry no branch, so those two sections are organisation-wide and labelled.
3. **FHIR.** A summary `MeasureReport`, read-time from the snapshot (`nacada_fhir.py`): `reporter` =
   the branch, one `group` per section, one `stratifier` per breakdown, withheld counts carry the
   `data-absent-reason` extension (`masked`), with a `Provenance` for who compiled it. No patient data,
   so no `EpisodeOfCare` hook. Examples in `mhp_program/fhir_examples/` (routine month, small-numbers
   edge case, no-activity omission) are checked by the CI conformance step. VERIFY with NACADA: the NDO
   indicator codes and any Measure canonical they publish. Until then they are local `urn:citramac:` systems.

Reversibility: cheap. Old-format reports (SudRehabPlan counts, "Mark exported") are kept as they were
and cannot be sent. An email cannot be recalled once it has gone, which is why the send is confirmed.

### 2026-11-03 — roles: platform roles on the platform, organisation roles in each organisation

On the owner's instruction ("platform roles should remain platform, organisational roles on
organisations … clean … up to 100 personnel"):

1. **Two catalogues, never mixed** (`apps/accounts/catalogue.py` "Roles"). Platform-team roles
   (Super Admin, Support Agent, Billing Admin, MFL Verifier, Platform Auditor) are held only by
   platform accounts and carry only platform permissions; Super Admin → Platform Roles & Team shows
   nothing else. Organisation roles are held only by that organisation's staff and carry only
   organisation permissions. Auditor is an organisation role (it had been filed under the platform).
2. **Each organisation owns its roles** (`apps/accounts/roles.py`). A new organisation gets its own
   copy of each standard role; its Org Admin may rename a copy, change its permissions, copy a role
   and add custom ones, and nothing reaches another organisation. The `organization=None` rows are
   only the starting definitions; nobody is given them. Legacy duplicates (Therapist, Supervisor,
   Billing Clerk) are kept only where someone holds them.
3. **Built-in roles are recognised by `Role.system_key`, never by name.** Org Admin and Auditor are
   locked (name and access fixed); their names, and Super Admin's, are reserved, so a custom role
   can't look like an administrator. Roles are retired, never deleted, and only once nobody holds
   one. Permission changes on a role are written to the audit trail.
4. MSE risk alerts go to holders of `clinical.risk_alerts.receive` (was: roles named "Supervisor").

Migration `accounts 0020` moved everyone onto their organisation's copies with identical
permissions and admin status (checked per person before/after); it removed only roles on the wrong
side, which granted nothing. Not clinical data, so no FHIR resource. Reversibility: cheap — the
migration's reverse sends holders back to the shared definitions.

Open for the owner: platform-team roles other than Super Admin still can't open the console (that
needs a scoped cross-tenant read path, a security project of its own); `LEGAL_FORM_CATALOGUE`
`signer_roles` are still role names (empty by default).

### 2026-11-05 — professional profiles, Org Admin setup checklist, NACADA email in Branch Settings

On the owner's decisions of 2026-11-05:

1. **NACADA reporting email** is set in Org Admin → Branch Settings → NACADA reporting (it was
   only on the clinical report page, which Org Admins never reach). Changes to `Organization`
   fields are now audited under that organisation (`sysadmin_audit.audit.write_entry`), so they
   appear in its own audit log; `*_encrypted` fields go into any audit diff only as a short hash.
2. **Organisation setup checklist** (`apps/tenancy/setup_checklist.py`) on the Org Admin
   dashboard: NACADA email, branch registration/licence, SMTP (recommended), the admin's own
   profile, staff profiles awaiting verification or not submitted. One in-app notice at sign-in
   per distinct set of outstanding items.
3. **Professional profiles** (`apps/accounts/practitioner_profile.py`). Staff whose roles need a
   registration (by `Role.system_key`, or any role carrying `clinical.care.record` /
   `clinical.medication.prescribe`) fill in their own: regulator, registration number +
   certificate, current practising licence number/dates + document, qualifications + certificate;
   NACADA accreditation and indemnity cover if held. Everyone needs a mobile number. Submitting
   notifies every Org Admin and holder of the new `staff.credentials.verify` (default: Clinical
   Supervisor), in-app and by email; one of them verifies or returns it with a reason (never their
   own). History is the append-only `PractitionerCredentialReview`; submit/verify/return are
   `CREDENTIAL_*` audit entries; every document download is audited. Existing staff are reminded at
   their next sign-in, and a banner shows until the profile is complete and verified.
4. **Only an expired practising licence blocks signing** (`require_current_licence`, at every
   clinical signing point). An incomplete or unverified profile never blocks. Daily reminders at
   `PRACTITIONER_LICENCE_REMINDER_DAYS` (60/30/7/0) and once expired, for the licence, NACADA
   accreditation and indemnity, to the person and the reviewers.
5. **New standard roles** Clinical Officer (starts with Doctor's permissions) and Counsellor
   (Clinical Psychologist's), copied into every organisation by `accounts 0022`.

FHIR: workforce data, not patient data — `Practitioner.qualification` / `PractitionerRole.code`,
not emitted yet, no `EpisodeOfCare` hook. Reversibility: cheap. Everything is additive and no
signed record changes; the signing block only affects future signatures.

VERIFY (owner, before go-live): the regulator for each role (`ROLE_REGULATOR`) — especially the
radiologist and the Counsellors and Psychologists Board; whether each regulator issues a separate
practising licence; each regulator's identifier `system` URI; whether NACADA accreditation should
be required for any role (it is optional today).

### 2026-11-05 — appointment messages by SMS / email; clinical dashboard

On the owner's decisions of 2026-11-05 (mapping confirmed before building, §7):

1. **Consent first.** Two new consent types, `APPOINTMENT_SMS` and `APPOINTMENT_EMAIL`, in the
   existing append-only `ConsentRecord` store (FHIR `Consent` on the Patient — about contact, not
   care, so not on `EpisodeOfCare`). Recorded at registration or on the client's Legal & consent
   view, each against the facility's own `APPOINTMENT_MESSAGES` wording (Org Admin → Consent
   wording; the system never writes consent text). Only an explicit YES sends on a channel; no
   wording means nothing can be recorded and nothing is sent. VERIFY: a coded Consent category.
2. **What is sent** (`apps/client_registry/appointment_messages.py`): when booked, when moved, and
   the reminder `APPOINTMENT_REMINDER_HOURS_BEFORE` ahead (not sent if the booking message for that
   time went inside the window). Not on cancellation. **Discreet**: organisation, branch, date and
   time only — never type, clinician, service or anything clinical. A branch with SMS reminders
   off sends no SMS.
3. **Through the outbox.** Every message is a `NotificationDelivery` (dedupe key
   `appointment:<id>:<kind>:<time>`), so its outcome is recorded and shown on the appointment and
   the dashboard — the old reminder sent directly and marked itself sent whatever happened (§4
   "never silent success"). FHIR: a `Communication` per message (not emitted yet).
4. **Behaviour change:** existing clients get no reminders until their answer is recorded.

Clinical dashboard: the triage card uses the same rows as the triage queue
(`shared/TriageWorklistRow.tsx`) with priority, overdue, re-check detail and due time, plus the
true overdue count; My tasks is collapsed with paging (10 a page); today's appointments with what
was sent; recent activity paged; the static pathway strip is collapsible. Reversibility: cheap —
additive, no signed record changes.

### 2026-11-05 — one professional document layout; Preview and Download PDF

On the owner's decisions of 2026-11-05: every printable document uses one server-rendered layout
(`apps/documents/printing.py`, templates under `apps/documents/templates/documents/print/`):
A4, letterhead with the organisation's logo, the branch's
contacts and registration numbers (KMPDC, facility licence, SHA facility code), a title and
reference block, consistent sections, a signature block, and on every page the document
reference, "Confidential" and "Page x of y". The same HTML is the on-screen Preview and, through
WeasyPrint (`weasyprint==70.0`; Pango + fonts in the image and CI), the downloaded PDF
(`?output=pdf`). Rendering never fetches anything remote — the logo is read from our own media
and embedded; the PDF engine accepts only `data:` URLs. Previews are served with a no-script CSP.
Every preview and download is audited.

Covered: the catalogue documents (`documents/generated/<id>/print/`, including every referral
letter), the statutory legal forms (`care/legal/documents/<id>/print/`), the invoice and statement
(`claims/clients/<id>/billing/{invoice,statement}/print/`), the signed discharge summary
(`care/discharges/<id>/print/`), the signed triage assessment (`care/assessments/<id>/print/`,
question wording in `care_pathway/triage_print_items.py`, generated from the signed-triage page's
table), the breach notices and register (landscape), the record copy for an access request
(`compliance/subject-requests/<id>/print/` — downloading the PDF releases the copy: EXPORT entry,
request fulfilled; a preview is only a VIEW), the staff list (Org Admin only, landscape) and the
NACADA NDO report. Not covered: the v3 encounter screen's `ReferralPacket`, which holds only a
destination and FHIR data.

FHIR / HIE: layout is ours — neither FHIR nor the HIE specifies how a document looks. What the
PDF enables: Kenya Core's DocumentReference example carries `application/pdf`, and SHA claim
attachments are PDF files. Attaching the PDF to a `DocumentReference` (type code VERIFY) and to SHA
claims is a later step, not done here. A signed document reprints from its frozen content; the
letterhead's logo and registration numbers come from the current organisation and branch.
Reversibility: cheap — presentation only, no record changes.

### 2026-11-05 — clinical dashboard: "My work" is the clinician's own

On the owner's decisions of 2026-11-05: the dashboard opens with **My work** — only what is the
signed-in clinician's — and below it, clearly labelled, **Shared with the branch**.

- **My clients** = the caseload (`client_registry.views.caseload_patients`: registered doctor,
  care-team membership, or consultant on the current admission) — one definition for the
  caseload page, My tasks and the dashboard.
- **My tasks** (`attention.my_tasks`) = items for my clients, CareTasks assigned to me by name,
  CareTasks given to a team whose role I hold and not yet taken, and decisions waiting on me; each
  says why it is mine, and a task already listed for my client is not repeated. (It used to list
  every client in care, up to 200 in no particular order.)
- **My appointments today** = where I am the clinician (`provider`).
- **RED / ORANGE among my clients** by latest triage priority.
- Branch figures are labelled as shared. **Outpatients in care** = an open episode and not
  admitted (it was "everyone ever registered minus inpatients"), and "new today" counts the same
  group. Cancelled appointments are left out of every list.

Not clinical data capture — no FHIR change. Reversibility: cheap (read-only views).

### 2026-11-06 — one note store; v3 encounter screens retired; HIE/FHIR R4 tightening

On the owner's decisions of 2026-11-06 (mapping for the note copy confirmed before building, §7):

1. **Clinical notes: one store.** This closes the open §5 item from 2026-10-21. Every v3
   `clinical_encounter.SoapNote` is copied once into `care_pathway.ProgressNote` (migration
   `care_pathway 0053`, logic in `soap_archive.py`). The copy keeps the note's patient, encounter,
   episode, author, times and status (signed stays signed, an unsigned note becomes a draft). Its
   text is the Subjective / Objective / Assessment / Plan sections under headings. Its type is
   `SOAP_V3`, an inactive `note-type` code, so it labels these copies but can never be used for a
   new note. `source_soap_note` links each copy to its original. SoapNote rows are a read-only
   archive and are never edited. A correction is an addendum of an ordinary type. ProgressNote is
   branch-scoped by its episode *and* its encounter, so a copy with no episode stays in its
   encounter's branch. R4: DocumentReference (not emitted yet). Reversibility: cheap. The copy
   is additive, and reversing removes only copies that have no addendum.
2. **v3 screens retired.** The Triage & MSE and Clinical Encounter (SOAP) pages are gone, along
   with their encounter endpoints (vitals, MSE, SOAP, orders, prescriptions, referrals) and the
   `offline_sync` push/pull API. Their old routes redirect. The in-memory offline queue from the
   2026-09-29 amendment went with them, because those screens were its only users.
   `offline_sync` rows stay as an archive. Pharmacy prescribes through the same structured
   prescribing module as the client record. Signed v3/v4 triages are unchanged.
3. **Encounter.** Opened through the API only as `OUTPATIENT` (the other types are opened by
   their own workflows), joins the client's open `EpisodeOfCare`, and its subject, type and
   episode never change. `encounter_type` is a coded choice. A diagnosis's encounter and ICD-11
   code are fixed once it is recorded, and `recorded_by` (`Condition.recorder`) is kept.
4. **What leaves the facility.** The SHR shares encounters by allow-list (`SHR_ENCOUNTER_TYPES`
   = triage, intake, psychiatry, inpatient, outpatient), never by deny-list, so psychotherapy and
   untyped encounters stay in the facility. The referral document bundle and its "transmit" path
   were removed (DHA has no destination for them, per 2026-10-23). The admission bundle is the
   Encounter (class IMP, in its episode) plus a RiskAssessment only when a risk was recorded. It
   carries nothing that reveals the legal basis, and no treatment Consent (that is the visit's
   VisitConsent). The substance-use Observation is category `social-history` with a text-only
   code. VERIFY: a LOINC code for it, before any is emitted.
5. **SHR send queue.** The bundle id follows the content, so a corrected diagnosis is a new
   bundle and the same content is not sent twice. A person may resend a FAILED bundle (same id,
   so not a blind retry). Consent is checked again at delivery, so a bundle queued while the HIE
   was down is not sent after the client withdraws (closing the visit is not a withdrawal).
   HIE_DISCLOSURE is audited when the SHR accepts the bundle, not when it is queued. A diagnosis
   with no stated certainty is never sent as "provisional"; it is listed as omitted.
6. **Kenya Core identifier slices** (nationalId, shaNumber, …, read from the vendored package)
   are `use=official`, and only the current one is carried; a superseded one is withheld.
7. **SHA claims are scoped to the visit.** Only the diagnoses on the visit's episode (or, with no
   episode, encounters since it opened) are sent, and a charge from outside the visit is refused
   by name. Each diagnosis send is an HIE_DISCLOSURE (codes only); so is each Client Registry
   lookup (identifier type, never the number).
8. **Entered in error** (R4 `entered-in-error`) is the correction for an encounter or diagnosis
   whose subject or code is fixed: a reason, audited, and an encounter takes its diagnoses with
   it. Not a certainty in `intake-dx-status`. Such records are never shared, billed or counted.
   Task `PENDING` is R4 `in-progress`; a finished episode carries `period.end`.
9. **Every read of the client record is audited.** One VIEW entry per successful GET of a
   `care/clients/<id>/…` URL (route named, never content), plus the inpatient, registry and
   attachment detail/list reads; a free-text search term is recorded as "(search)", never what
   was typed. Every client-record table is classified (mental health, financial, administrative
   or general clinical) and a test fails if a new one is not; encounters, diagnoses, prescriptions,
   admissions and episodes are now mental-health records for retention and audit labelling.
10. **Consent wording is the facility's, looked up by the server.** Registration and the patient
    consent endpoint record each decision against the active Consent wording (Org Admin →
    Consent wording; HIE decisions share the data-sharing wording). Text sent by a browser is
    ignored. With no wording set, no decision is recorded, and registration says so. The
    system-written draft text registration used to send (and store as "shown") is gone.
11. **Removed:** the never-installed radiology / theatre / MCH / mortuary scaffolding; the
    terminology "sync" stub and its nightly tasks (it would load any JSON into the code tables);
    the generic invoice create/edit API (invoices are issued and paid in the billing workspace);
    writes to `mhp/psychotherapy-sessions`, `mhp/sud-rehab-plans` and `mhp/urine-drug-screens`
    (read-only archives now) and the v3 session pages (their routes redirect).
12. **Conformance.** Every published example (all 34) passes HL7's validator in CI, not just
    the SHR ones. Document bundles carry `identifier` (`urn:ietf:rfc:3986` + `urn:uuid:`) and
    `timestamp` (bdl-9/10). Collection entries all have a `urn:uuid:` fullUrl, and their
    references resolve inside the bundle. Consent carries the wording version in `policyRule`
    (ppc-1, text only). A discharge summary names its signer rather than linking a Practitioner
    the bundle doesn't contain.

Still open from this programme, each waiting on an owner decision: nursing shift notes into
ProgressNote (they were never signed: copy as drafts, or as a separate unsigned-final status?);
retiring v3/v4 triage signing (the test fixtures sign v3-shaped triages and need rebuilding on
v5); freezing the free-text legal fields of admissions made before 2026-10-22 (current legacy
inpatients still need review dates kept); and drug coding from Kenya Core (prescribe by
`generic-products-cs` product or `active-components-cs` ingredient; allergies coded by
ingredient, which Kenya Core requires); and the ICD-11 code list, which is still the 16-code
"illustrative stub" seeded by `dha_interop 0002` from memory (§6). Replacing it with an import
from WHO's ICD-11 MMS release, and blocking unverified codes, would stop diagnosis recording and
SHA billing until the import is run. The legacy identifier columns on Patient stay: every
save copies them into PatientIdentifier rows, which are what FHIR reads.
*Since closed: ICD-11 (2026-11-10), v3/v4 triage signing (2026-11-13), drug coding
(2026-11-30). Still open: nursing shift notes, legacy free-text legal fields.*

Reversibility: cheap. Everything is additive or removes unused write paths. Entered-in-error and
the consent rule change only future records, and no signed record is changed.

### 2026-11-07 — documents in the organisation's colours

On the owner's instruction ("make documents follow org themes, greyscale is boring"), the
2026-11-05 layout is no longer greyscale. Every printed document takes its accent from the
organisation's own theme (`printing.brand_colours`): the light-mode `primary` / `primary_dark`
in `Organization.theme_overrides`, else its branded-login `primary_color`, else the platform
theme, else the product default. The colour goes on the letterhead rule, facility name, title,
section headings and table-heading tints; body text stays black on white, a pale brand is
darkened for headings until it reads on white (4.5:1), and only validated `#rrggbb` values
reach the stylesheet. The logo is embedded in its own colours. Like the logo, the colour comes
from the current theme, so a signed document reprints in today's colours with its content
unchanged. Reversibility: cheap — presentation only, no record changes.

### 2026-11-09 — professional profiles: many licences and qualifications, every document beside its upload

On the owner's instruction ("every document needed … must be next to a place to upload it; a
practitioner can have many licences and degrees or certs"): practising licences, degrees,
diplomas and certificates are entries of their own (`accounts.PractitionerCredentialItem`), as
many as the person holds, each with its own document. Choosing to add one shows its upload slot
at once (a file picked before saving goes with the entry). The registration certificate, NACADA
certificate and indemnity cover sit next to their own fields; there is no separate documents list.

- A profile needs at least one licence and one qualification, and every entry its document.
- The licence in force is the latest-expiring one from each regulator, so a renewal added as a new
  entry supersedes the old one. Signing is blocked when any regulator's licence in force has
  expired (the 2026-11-05 rule, generalised). Each one is reminded separately.
- Editing an entry or its document clears only that entry's verification and returns the profile
  to draft. Verify stamps every entry. Removing an entry hides it (`removed_at`); the row and file
  are kept, and review snapshots list the entries.
- `PractitionerCredential.qualifications` (the line the Mental Health Act forms print) is written
  from the qualification entries and is no longer editable in the Org Admin credential drawer.

FHIR: each entry is a `Practitioner.qualification` (not emitted yet). Workforce data, no
`EpisodeOfCare` hook. VERIFY items unchanged (regulator identifier systems, no qualification code
system invented). Migration `accounts 0025` copies each profile's single licence and its
qualifications line + certificate into entries, keeping the files and verification. Reversible
(checked forward and back). Reversibility: cheap. No signed record changes, and signed MHA forms
keep the qualifications they were signed with.

### 2026-11-10 — ICD-11 from WHO's release; the stub list retired

On the owner's instruction ("pull the icd 11 and do everything"; "I need accurate repo FHIR, ICD-11"),
this closes the open ICD-11 item from 2026-11-06.

1. **Source.** WHO's ICD-11 MMS **2026-01** simple tabulation, vendored unchanged with its SHA-256
   in `apps/dha_interop/icd11_release/` (provenance and the CC BY-ND 3.0 IGO licence are in
   `SOURCE.md`). Migration `dha_interop 0009` loads it on deploy: 35,664 codes, each stamped with
   its release, chapter and leaf flag. Later releases are loaded with `manage.py import_icd11
   <zip> --release <id> --sha256 <hash>`. A code missing from a later release is retired, never
   deleted. Every import is a `TerminologySyncRun`. The admin view of the index is read-only.
2. **Only WHO codes can be recorded.** A new diagnosis needs a code from the loaded release that is
   not retired and is in chapters 01–25. Chapters V, 26 and X are supplementary or extension codes
   and are never recorded on their own. Search offers only those codes, matches on every word typed,
   and marks codes that have more specific codes below them.
3. **The stub list was wrong.** Five of its 16 codes (6C4B, 6C45, 6A25, 6D10, QA02) meant something
   other than their shown title (table in `SOURCE.md`). Each diagnosis now keeps the display text it
   was recorded with (`DiagnosisCode.icd11_display`, backfilled by `clinical_encounter 0011` before
   the titles changed) and the release it came from. A stub-era diagnosis whose code means something
   else in WHO is flagged (`code_review_reason`), not rewritten. It shows the recorded text marked
   "ICD-11 code under review", without the code. It is not sent to the SHR (listed as omitted),
   billed to SHA, or emitted as a FHIR coding (only `Condition.code.text`). A clinician corrects it
   with entered in error plus a new diagnosis. Reversibility: cheap. No signed text changes. **Not
   reversible:** any wrong code already sent to SHA or the SHR before today. The owner should check
   the SHA and HIE disclosure audit for the five codes.
4. **Examples.** Published examples use WHO leaf codes (6A70.1, 6C40.20) with WHO's titles. CI's
   conformance step now includes `test_icd11.py::FhirR4ConformanceIcd11ExamplesTests`, which fails
   on any example ICD-11 coding that is not a WHO leaf code with WHO's display. HL7's validator still
   passes all 34 examples.

### 2026-11-10 — every triage task has a named assignee

On the owner's instruction ("on triage, every task must have an assignee from drop down"; chosen:
a named person, per task, including the tasks a signature raises):

1. **Section N.** Each ticked action has its own drop-down of the organisation's clinical staff
   (`clinical.care.record` holders who can open the triage's branch, `task_assignees.py`). "Register
   as tasks" needs a person for every ticked action. A team or free text is refused. Each person is
   told in-app (`task_notify`).
2. **Tasks raised by signing** (call-back, PEP / emergency-contraception decision, urgent medical or
   psychiatric review, referral out, duty to protect, psychiatric review on withdrawal) are listed
   before signing (`triage_sign_v4.signing_tasks`, in the evaluation as `signing_tasks`). Each needs
   a named person, or the triage cannot be signed (`missing_keys` `task_assignee_<focus>`). A
   psychiatric review raised by an intake (not a triage) still goes to Psychiatry with no assignee.
3. FHIR: `Task.owner` is the person's name as display text, as before. Nothing else changes.

Reversibility: cheap. Tasks already registered keep their owner text, and no signed triage changes.

### 2026-11-10 — Clinical Report; Operational overview corrected

On the owner's decisions of 2026-11-10 (design and mapping confirmed before building, §7):

1. **Clinical Report** (`apps/care_pathway/clinical_report.py`, Reports & analytics → Clinical Report).
   It covers one branch and a period, opening on last month at the working branch. Sections: new
   episodes (by sex and age), clients triaged (by their latest final priority in the period), the
   top 10 ICD-11 codes by client (WHO titles; ruled-out and entered-in-error not counted; a code
   under review is counted but not named), admissions, discharges, risk alerts (an alert counts for a
   branch when the client had an episode open there when it was raised), psychiatric reviews for
   withdrawal (raised, current status, outcome), waiting time, and episodes closed. It reuses the
   NACADA report's counting and its small-number rule (1–4 → "<5", plus the secondary withholding).
2. **Computed when opened, never stored.** Counts only, with no names, identifiers or free text. It
   is open to clinical staff (`clinical.care.record`) and Org Admin, for their own branches. Every
   screen view, preview, PDF and FHIR read is a VIEW audit entry (`care_pathway.clinicalreport`, with
   the period and output). Preview and Download PDF use the shared document layout.
3. **FHIR.** A summary `MeasureReport`, read-time, on the NACADA mapping (`nacada_fhir`, now taking
   its measure and code systems as parameters): reporter = the branch, one group per section,
   withheld counts carry `data-absent-reason` `masked`, plus a `Provenance`. Local
   `urn:citramac:…clinical-report…` codes. VERIFY with DHA whether a published Measure is expected
   for facility clinical reporting. Examples in `care_pathway/fhir_examples/clinical-report-*.json`
   (routine month, small-numbers edge case, no-activity omission). CI's conformance step runs
   `test_clinical_report.py`, and HL7's validator passes all 37 examples.
4. **Operational overview** (`care/reports/`) shows how things stand now. "Registered clients"
   (everyone ever registered) is now **Clients in care** (an open episode). "Signed triage
   assessments" (all time) is now **Triages signed today**. The priority table counts each client in
   care once, by their latest triage, instead of every triage ever signed.

Reversibility: cheap. Both reports are read-only, nothing is stored, and no signed record changes.

### 2026-11-12 — psychotherapy note: changes across sessions; FHIR document with our own profiles

On the owner's instruction ("do all") after a gap review of the psychotherapy module guidance against
what was built (mapping confirmed before building, §7). The five questions, safety question, risk-language
prompt, therapy-model registry, output sections, goal links and sign-off were already in place.

1. **Changes across sessions (PSY-CHANGE), from recorded data only.**
   - When the session is linked to an outcome score, it is compared with the client's previous score on the
     same instrument, worded by that instrument's own change rule (`instruments.change_text`). The clinician
     decides: improvement, no clear change, deterioration or not relevant (`PsychotherapyNote.change_links`,
     migration `care_pathway 0056`). Until they decide, nothing is added to the note, and the note cannot be
     signed (`CHANGES_UNRESOLVED`).
   - A goal decided in the previous signed note shows that earlier decision beside today's.
   - The previous session's safety answer is named only when today's answer differs. "Not assessed" today
     after a previous "no" adds nothing, so an earlier no-concern statement is never read as today's.
   - Nothing is inferred from the narrative. History lines appear only when the author may read the previous
     note.
2. **FHIR R4 document** (`psychotherapy_fhir.py`, GET `care/psychotherapy-notes/<id>/fhir/`, signed notes
   only, same access as reading the note, a VIEW audit entry marked `output: fhir`).
   - The Bundle holds a Composition (7 coded sections, legal attester, `confidentiality` R), the
     Patient, EpisodeOfCare and Encounter, the safety-screen Observation (Risk & Safety section entry), and a
     Provenance for the signature plus one per amendment (an amended note is `status=amended`).
   - Every resource except Patient carries R + PSY, the codes DHA's SHR label catalogue offers.
   - Correction to the mapping first proposed: R4 `Observation.derivedFrom` cannot point at a Composition, so
     the Composition references the Observation instead.
   - The Composition is never sent to the SHR (2026-10-23).
3. **Profiles.** Kenya Core has no Composition profile, so ours are in `care_pathway/fhir_profiles/`:
   `psychotherapy-note` and `psychotherapy-safety-screen`, plus the CodeSystems / ValueSets they bind
   (`urn:citramac:`).
   - HL7's validator loads them in CI (`-ig apps/care_pathway/fhir_profiles`) and enforces cardinality,
     bindings and invariants (labels, the seven sections once each, the risk entry). It was checked to fail
     a copy with a label or section removed.
   - Three examples (`psychotherapy-note-*.json`: routine, edge with an amendment, safety not assessed) and
     `test_psychotherapy_fhir.py` run in the conformance step. HL7's validator passes all 40 examples.
4. **VERIFY:** the LOINC document type for a psychotherapy note; a LOINC / SNOMED CT code for the session
   safety screen; the DS4P psychotherapy-note sensitivity code; the Encounter.class code for an outpatient
   or virtual session; our canonical base for local profiles.

Reversibility: cheap. Additive. No signed note changes; the export is read-time.

### 2026-11-12 — group programme: programmes, session eligibility, admitted-first list; per-client FHIR

On the owner's decisions of 2026-11-12, after a gap review of the Group Programme Documentation
requirement against `group_programme.py`. One session, a separate entry per client, attendance,
optional observations, risk screening with follow-up tasks, corrections with an audit trail,
configurable categories and utilisation were already in place.

1. **Programme on the episode.**
   - `EpisodeOfCare.programme` → R4 `EpisodeOfCare.type`, one of the organisation's own
     `CareProgramme`s (local `care-programme` codes).
   - Org Admin adds, renames or retires programmes (Group programme → Programmes and session
     eligibility). None is seeded; a client without one is "Not assigned".
   - Clinical staff set it on the client's episode card (PUT `care/clients/<id>/programme/`). It is
     organisational data, not clinical content, and audited like every episode change.
2. **Session eligibility.** A category can be limited to programmes
   (`GroupProgrammeCategory.programmes`). A category with none is open to every client in care.
   Confirming a session refuses a client the category is not open to, and names them.
3. **Client list.** Admitted clients are shown by default; "Include outpatients in care" adds the
   rest of the open episodes. A client with no open episode never appears.
4. **FHIR, per client** (`group_fhir.py`, GET `care/group-programme/entries/<id>/fhir/`, audited
   VIEW with `output: fhir`).
   - The collection Bundle holds the Encounter (profile `group-session-entry`: this client only,
     `appointment` → the session, `episodeOfCare`; finished if present, cancelled otherwise) and the
     attendance Observation (profile `group-session-attendance`: coded attendance, the client's own
     observation as a note).
   - It also holds an Appointment that lists the facilitator only, a Procedure when present, the
     follow-up Task, the risk Flag, and a Provenance for the confirmation plus one per correction.
   - **No Group and no other attendee.** The cohort is never exported in a client's record (§4).
   - Attendance is not mapped to `Appointment.participant.status` (that binding has no verified
     mapping for absent or excused).
   - Three examples (`group-session-*.json`) and `test_group_fhir.py` are in CI's conformance step.
     HL7's validator passes all 43 examples.
   - VERIFY: an Encounter.class code for a group session; LOINC / SNOMED CT codes for the attendance
     observation and the follow-up task.

Reversibility: cheap. Additive (migration `care_pathway 0057`); no signed or confirmed record changes.
An eligibility limit affects only sessions confirmed afterwards.

### 2026-11-12 — psychiatric review requests originate in Psychiatric Nursing

On the owner's instruction, a nurse requests psychiatrist review from the
Psychiatric Nursing module, never from the shared Psychiatry/Pharmacy/Interventions prescribing
panel. The request creates one shared `CareTask` (FHIR R4 `Task`) for an active admission.
The Task hangs off the admission's R4 `Encounter` and `EpisodeOfCare`; its server-generated SBAR
is frozen on the request. The Kenya Core 1.0.0 `kenya-core-task` profile applies. Task.code uses
HL7 R4's `task-code` `fulfill`; the review result comes from the already-served local
`psychiatric-review-outcome` ValueSet and is recorded in `Task.output`.

Only staff with clinical-record and senior-review permissions see requests in “Needs my decision”.
The reviewing psychiatrist starts the Task and completes it with an active served outcome; a bare
status update is refused. The request and its SBAR are facility-internal and are not added to SHR
or SHA payloads. SBAR reads and Task transitions are audited; the audit trail fingerprints, but
does not copy, the SBAR text. The Task carries the configured restricted confidentiality label.
Published examples cover routine request, urgent/in-progress review, and a client-left outcome.

Reversibility: cheap — requests are additive and can be superseded with another request; no signed
clinical record is changed. The SBAR is a point-in-time snapshot and is never regenerated after
the request, so the psychiatrist sees the same handover that was raised.

### 2026-11-12 — client banner: care coordinator, care team, open tasks; banner kept in sync

On the owner's instruction ("do all", after a read of why the banner showed "Unassigned" and went
stale): the banner read only `Patient.doctor` (never set by any screen), the admission consultant and
`EpisodeOfCare.care_manager` (never set), so nearly every client showed "Unassigned"; and it loaded
once, refreshing only after some saves on the same page.

1. **Care coordinator** — R4 `EpisodeOfCare.careManager` on the open episode
   (`EpisodeOfCare.care_manager`), set on the client's episode card by clinical staff
   (`clinical.care.record`) from the organisation's clinical staff for the episode's branch. It opens
   no extra access; it puts the client on the coordinator's caseload ("My clients").
2. **Care team** — R4 `CareTeam.participant` (member, role, period), the episode's
   `EpisodeOfCare.team`, stored as `mhp_program.CareTeamMembership`. A member sees the client's full
   MHP content, so only the Org Admin or a holder of the new `clinical.care_team.assign` (default:
   Clinical Supervisor, `accounts 0027`) adds or ends one, never for themselves. A member is ended
   (`ended_at`, `ended_by`), never deleted (`mhp_program 0010`); only active members open content or
   count for a caseload. Roles are local codes (psychiatrist, doctor / clinical officer, nurse,
   therapist / counsellor, social worker, supervisor). VERIFY: SNOMED CT codes for
   `CareTeam.participant.role`. Not emitted to FHIR yet. Every change is a `CARE_COORDINATOR_SET` /
   `CARE_TEAM_MEMBER_ADDED` / `CARE_TEAM_MEMBER_ENDED` audit event (`care_pathway/care_team.py`).
3. **Banner.** Responsible clinician = the admitting consultant, else the care coordinator, else the
   registered doctor, with which one it is. The team line lists the active care team (else an
   admission's team name). An open-task count (initiated / in progress) is shown. Triage task
   assignees own tasks, not the client, so they are not named as responsible.
4. **Sync.** The banner reloads after any save in the client record, in every banner open for the
   client on the page and in the user's other tabs (`notifyClientChanged`, BroadcastChannel with the
   client id only — nothing stored, §5). Every 30 s while visible, and on focus, the page asks
   `care/clients/<id>/banner/version/` for an opaque fingerprint and reloads when it changes. The
   version route returns no record content and is the one `care/clients/<id>/…` route not written as
   a VIEW (`sysadmin_audit.middleware.NOT_RECORD_READS`); the reload it triggers is audited as usual.

Reversibility: cheap. Additive; no signed record changes. Ending a membership keeps its row.

### 2026-11-13 — e-signatures on consents; prescription confirmation fixed

On the owner's decisions of 2026-11-13 (method, signers and scope chosen; mapping stated before building, §7):

1. **Who signs, how.** Drawn on screen (finger, stylus or mouse) and witnessed by the staff member present,
   who signs as themselves every time. The client signs their own consent; a parent / guardian signs for a
   minor and a substitute decision-maker when they decide; on a family-involvement consent document (CON-04)
   the named family member / caregiver signs too, chosen from the client's contacts. A party who cannot sign
   has the reason recorded instead (still witnessed); the witness can never be "unable".
2. **Where.** Decision consents (`VisitConsent`): signed when recorded; a deferred (emergency) consent is
   signed when it is completed. Their scope is now a `capacity-decision` code (+ detail for Other), not free
   text; rows recorded earlier keep their text. Recording or completing one needs `clinical.care.record`
   (there was no check). Consent documents (catalogue CON-01..11): the parties sign the draft, and the
   clinician's "Authorize & sign" is refused until every required signature is on the current content.
   Mental Health Act forms are unchanged (not chosen).
3. **Facility wording for consent documents.** CON-01..11 were permanently blocked (VERIFY: no approved
   wording). Org Admin → Consent wording now sets each one's wording (`ConsentTemplate` types `DOC-CON-nn`);
   it is frozen into the document's content, printed above the signatures, and a document without it stays a
   structured draft. The system writes no consent text (§6).
4. **Store.** `documents.PartySignature`, append-only, RLS: role, name, relationship / contact, method, the
   PNG (in the database, never browser storage), its SHA-256, and the SHA-256 of the content signed. A
   document edited after signing no longer matches, and its signatures stop counting. The audit trail keeps
   the image only as a fingerprint (`image_png` joins `CLINICAL_CONTENT_FIELDS`). Every signature prints on
   the document's Preview / PDF.
5. **FHIR.** `Consent` (profile `signed-consent`: R + PSY, performer when active, policyRule) + `Provenance`
   (profile `consent-signature-provenance`: one `signature` per drawn signature, sigFormat image/png, the
   witness always present, signer-role codes from local `signature-role`) + Patient. Read-time:
   GET `care/visit-consents/<id>/fhir/`, GET `documents/generated/<id>/fhir/` (signed consent documents),
   each a VIEW audit entry. Three examples in `documents/fhir_examples/consent-*.json` (routine client, minor
   with guardian + family member, unable to sign); `test_consent_signatures.py` is in CI's conformance step,
   and HL7's validator passes all 49 examples (checked to fail with the witness or a label removed).
   Never sent to the SHR.
6. **VERIFY:** ISO-ASTM E1762 signature-type codes (Signature.type is local until then); with legal counsel,
   that a drawn, witnessed signature meets Kenyan e-signature and data-protection consent requirements for
   each consent — no statute is cited.
7. **Prescription confirmation (fixes 4fd930c).** A telephone / PRN order is confirmed only through its
   co-sign request: `clinical.cosign`, never the person who placed it, current licence, audited. Signing the
   request in "Needs my decision" confirms the order; declining leaves it permanently not administerable with
   the reason shown. One request per order. A PRN order always gets the PRN checks. Order type is the served
   `medication-order-type` value set.
8. **Registry.** The Clients page has search and opens newest-registered first (by surname on request).

   A telephone order names the prescriber who gave it (`PrescriptionItem.authorised_by`, any holder of
   `clinical.medication.prescribe` other than the person placing it), and only that prescriber can confirm or
   decline it; it waits in their "Needs my decision", not every senior's. A PRN order is confirmed by a
   senior clinician as above.

Reversibility: cheap. Everything is additive; no signed record changes. Consents and documents recorded
before today show no signatures; a telephone order placed before today names no prescriber,
so a senior clinician confirms it as before.

### 2026-11-13 — new triages are signed on v5 only

On the owner's decision of 2026-11-13, this closes the open "retiring v3/v4 triage signing" item from
2026-11-06. `services.sign_triage` signs only a v5 answer set (`triage_v5`). A v3- or v4-shaped draft
is refused with a message to reload, and reloading opens it on the v5 form (an editable triage always
opens on v5, keeping what the forms share). Triages already signed on v3 or v4 keep their record and
rule set: they still open and print on the form they were signed with. The test fixtures were rebuilt
on v5 (`care_pathway/tests.py` `v5_answers`). A test asking for a priority v5 does not recommend signs
it as the clinician's override with a reason, as the form does. FHIR: unchanged; a v5 signature emits
the vital-signs `Observation` it always did.

Reversibility: cheap. No signed record changes. Only future signatures are affected.

### 2026-11-16 — Triage v5 Section N: one psychiatric review action; described Other

On the project owner's instruction, editable v5 triages show one Section N action,
**Psychiatric review**, instead of routine / priority / urgent variants. The action is
available at every triage priority; RED / ORANGE remains urgent and YELLOW / GREEN remains
routine on the FHIR Task, while the exact priority remains on the linked Encounter. If acute
medical escalation calls for psychiatric review, it reuses this same task rather than raising a
second general review. Withdrawal rules and trigger conditions are unchanged, but their
recommendation and auto-trigger pathway now point to **Psychiatric review**; the separate
withdrawal-triggered task retains its coded-outcome workflow. Signed v3/v4 triages are unchanged.

**Other** is last. Selecting it opens a required description field; registering it as a task
requires the description, which is stored in `CareTask.action_detail`. The audit trail keeps
only a fingerprint of that free text. Task assignees remain named people.

FHIR: R4 `Task` uses the served local `triage-action` code; Other's description maps to
`Task.description`. The Task references the triage Encounter, whose `EpisodeOfCare` link
provides the episode connection. Task resources are not on the SHR export allow-list.
VERIFY: a profile and bound ValueSet for the general triage-action Task; this change adds no
canonical URL or new code system.

Reversibility: cheap. The task detail field and action are additive; signed triage answers and
legacy form behavior are not rewritten.

### 2026-11-16 — registration: required details for an identified client

On the owner's decision of 2026-11-16, an identified client needs, besides first and last name:
sex, date of birth (or an estimated age when it is not known), a mobile phone, and a next of kin /
emergency contact with a phone. `services._require_core_details` enforces it on a registration
submit, an identity resolution (upgrade in place, not a merge into a client who already has them)
and a details edit; the registration form marks the fields with a red asterisk and checks them
before sending. Unidentified and emergency (identity unknown) records still need none of them. A
value already on file counts, so a returning client is not asked again; an edit cannot clear one.
Identity resolution now also saves the next of kin it is given. FHIR: unchanged (`Patient.gender`,
`birthDate`, `telecom`, `contact`). Reversibility: cheap — validation only, no record changes.

### 2026-11-16 — client registry actions; the full client report connected

On the owner's instruction, each row in Clients has a ⋮ menu: **View registration details** (a
read-only drawer of the record as currently saved — the registration endpoint, audited as any
client read), **Full client report**, and **Open client record**.

The full client report (`care_pathway/client_report.py`, written 2026-11-12 but never routed) is now
served at `care/clients/<id>/report/` and `…/report/print/` (Preview / Download PDF, template
`documents/print/client_report.html`) and shown at `/clinical/clients/<id>/report`. It covers every
triage (with re-checks) and every intake first to latest, the care plan, admissions, interventions
with their delivery records and psychotherapy sessions, group sessions, outcomes, discharges, signed
notes and follow-up. Clinical staff only (`clinical.care.record`); every opening is a VIEW and every
PDF an EXPORT audit entry. Read-time, nothing stored, so it always reflects the record.

Access: the module's docstring said the owner had decided psychotherapy session notes were for all
clinicians; no such decision is recorded here, so the report applies the same rules as each record's
own screen — psychotherapy content for the note's author or the client's care team
(`psychotherapy.can_read`), process notes and restricted intake fields for
`clinical.restricted_content.view`, a discharge summary in full for `can_view_discharge_in_full`.
Withheld content is marked as withheld, never silently dropped. **Owner to confirm** if all
clinicians should see psychotherapy content in this report. FHIR: no new resource (a read-time view
over existing records). Reversibility: cheap — read-only.

### 2026-11-17 — Individual and Family Psychotherapy as separate Interventions modules

On the owner's decisions of 2026-11-17 (mapping confirmed before building, §7):

1. **Two modules.** The Interventions module `psychotherapy` is shown as **Individual Psychotherapy**
   (code unchanged, so past individual deliveries, care-plan links and the "Psychotherapy" tariff keep
   working) and a new `family_psychotherapy`, **Family Psychotherapy**, delivers the care plan's
   "Family intervention" (`ACTION_MODULES["family"]`). "Psychological therapy" stays on Individual.
   Each module starts and lists only its own session type. The served `intervention-module` value set
   carries both (migration `care_pathway 0063`).
2. **Billing.** Signing a family session note records the delivery on Family Psychotherapy and charges
   the facility's **"Family Psychotherapy"** tariff line. It is seeded for every organisation with no
   rate; until the Org Admin prices it, the module shows "No rate configured" and nothing is charged.
   No price is invented.
3. **Past records.** Earlier family-session deliveries move to the new module (module label only; the
   signed note, dates, provider, signature and any charge already raised are unchanged).
4. **Opening a psychotherapy module goes straight to its session page.** The "Start a therapy episode"
   card is gone. For a client's first session the page asks only what the server requires: the therapy
   approach (coded, `therapy-modality`; Family pre-selects "Family therapy" for the clinician to
   confirm) and that the limits of confidentiality were explained and agreed, plus an optional number of
   sessions. Frequency, trauma phase, care-plan goal and the two supervision checkboxes are no longer
   asked for new courses of therapy; existing values are kept.
5. **Number of sessions** can be set or changed on the session page (PATCH `care/therapy/<id>/plan/`,
   1–100 or blank).

FHIR: unchanged — the note, its Encounter and Provenance, and the InterventionRecord (Procedure) mapping
are as before; only the local module code of a family delivery differs. Reversibility: cheap. No signed
record changes. Reversing `0063` moves the deliveries back, restores the value set and removes the
tariff line while it is unpriced and unused.

### 2026-11-18 — care plan: decide actions only; safety planning delivered in Interventions

On the owner's decision of 2026-11-18 ("the care plan is the suggested actions to be worked on in
Interventions"; client agreement removed):

1. **Care Plan is one screen.** Accept, modify or decline each recommended action. When the plan conflicts with the client's risk (`care_plan.conflicts`), it also asks
   for the rationale and a senior reviewer. The "With the client", "Tasks & reviews" and
   "Documented actions" tabs are gone. Interventions tracks delivery. The nursing care plan moved to
   Psychiatric Nursing → Nursing care.
2. **Signing no longer needs** client agreement or disagreements, a signed safety plan, the
   72-hour contact or a named follow-up clinician (`care_plan.outstanding`). The safety control is
   the decision. A suicide-risk finding recommends "Safety plan / enhanced observation", which must
   be accepted, or declined with a written reason. A recorded plan or intent with no safety action
   is still a conflict that needs a rationale and a senior co-signature. "What matters", client
   agreement and disagreements and the client-acknowledgement view are no longer captured (the API
   ignores them, and the acknowledge endpoint is removed). Signed plan versions keep what they
   recorded.
3. **Safety planning** (Interventions → Observation & safety, `SafetyPlanModule`): the client-held
   safety plan (same `SafetyPlan` store and versioning), the crisis & relapse plan, lethal-means
   counselling and the 72-hour contact. The contact is booked as a follow-up appointment when it is
   saved, not at plan signing. The follow-up clinician is the episode's care coordinator
   (`EpisodeOfCare.careManager`), never a typed name. `GET …/safety-plan/?peek=1` reads the latest
   version without creating a draft, so viewing never starts a revision. Saving plan details now
   needs the clinical permission signing uses.
4. **Family involvement and advance statement** are recorded in Legal & consent, beside the consents
   they depend on (same care-plan fields). Naloxone and OAT are recorded only in Interventions →
   Opioid Agonist Therapy. The opioid conflict points there.

5. *(Reversed 2026-11-27: goals are captured again.)* **Goals are no longer captured on the care plan** (owner, same day: a goal linked to an action
   was shown nowhere but psychotherapy). Goals already saved stay on the plan and in signed
   versions, and psychotherapy sessions still show them. New plans have none, so new sessions have
   no plan goals to record progress against (psychotherapy guidance §8) until goals are given a home
   that the delivering module reads.

FHIR: unchanged. Same stores, no new resource or code. Reversibility: cheap. No signed care plan,
safety plan or record changes; only plans signed from today are signed under the new rule.

### 2026-11-18 — admission: one guided path, voluntary or involuntary

On the owner's decision of 2026-11-18 (flow and mapping confirmed before building, §7):

1. **One place to start.** Inpatient Admissions is the only place an admission is started:
   1 client & reason → 2 Voluntary or Involuntary, then that type's legal steps as a checklist →
   3 bed & admit. Voluntary: capacity assessment, the client's or guardian's application, the
   admitting officer's decision. Involuntary: the related person's application, the signed medical
   recommendation(s), the decision. Bed & admit unlocks only once the legal status is Active.
2. **Legal & consent and Interventions → Admission** show the status and what happens after
   admission (notice to leave, conversion, ending, rights, tasks, documents). They no longer start
   a first application. They link to "Start an admission" or "Continue admission" instead.
3. **The admitting officer may decide in the same flow.** Someone holding
   `clinical.admitting_officer` who is admitting records the decision there. Otherwise the signed
   application waits in the admitting officer's My tasks ("Admission decision", `kind`
   `admission_decision`, `legal_status.awaiting_decision`). An involuntary one waits only once its
   required recommendations are signed, and opens on the admission page.
4. **Capacity is recorded once.** New admissions no longer ask the free-text "Capacity assessed"
   and consent notes. The formal capacity assessment the voluntary application requires is the
   record. Admissions made earlier keep their values.

FHIR: unchanged. The admission is an `Encounter` (class IMP) in its `EpisodeOfCare`. Guardian
consent is the existing `Consent`. The legal status stays local, with no verified R4 home (VERIFY,
unchanged), and is never sent to the SHR. Reversibility: cheap. Same stores, forms, signatures and
statutory checks; no signed legal form or admission changes. Still open: renewal of involuntary
status, the rights text, and the seven legacy free-text legal fields on earlier admissions.

### 2026-11-18 — CITRAMAC brand colours; platform and organisation icons

On the owner's instruction, the product defaults (used until an organisation sets its own theme)
are the CITRAMAC brand: Green `#2E705F` and Deep Amber `#d07428`. The defaults live in
`frontend/src/theme/tokens.css`. The token names (`--green`, `--green-dark`) are historical.

- **Light mode.**
  - Primary (buttons, links, focus rings, active states, active tab underline) is `#d07428`.
  - Secondary (button hover, heading accents, KPI numbers) is `#2e705f`.
  - The sidebar is `#2e705f`, and the current page's link is `#d07428` with white text.
  - Sign-in screens reverse this: green buttons that turn amber on hover. A branded sign-in page
    falls back to green when the organisation has no login colour.
- **Dark mode.**
  - Fills (buttons, sidebar) are `#2e705f`.
  - Green used as text, links, icons and focus outlines is lifted (`--brand-green-text`, 55%
    mixed with white) so it reads on the dark background.
- **Status colours** (danger, warning, triage priorities) are unchanged and never take a brand
  colour.
- **Readability:** white on `#d07428` is 3.4:1, below 4.5:1 for normal-size text. This was
  accepted by the owner.
- **Printed documents and system emails** default to `#2e705f`. Migration `tenancy 0024` moves
  organisations still on the old default login colour (`#006e51`) to it, and leaves any chosen
  colour as it is.
- **Icons** are shown white on a green 44 px tile in the sidebar.
  - The platform has an icon (Super Admin → Platform Branding, `PlatformBranding.icon`,
    `tenancy 0025`), used only in the platform console.
  - Each organisation has an icon (Org Admin → Branch Settings, `Organization.icon_url`,
    `tenancy 0026`), used only in its own sidebar.
  - The logos stay for the sign-in screens.

Not clinical data, so no FHIR change. Reversibility: cheap. These are presentation defaults and
additive fields; no record changes.

### 2026-11-18 — Section N, the care plan and Interventions as one piece of work

On the owner's decisions of 2026-11-18 (mapping confirmed before building, §7): a ticked Section N
action, registered as a named person's task, is added to the episode's care plan as an accepted
action, marked "Started at triage by …" (`apps/care_pathway/triage_care_plan.py`). That opens its
Interventions module, and the triage task is the action's task (`CareTask.care_plan_activity`,
migration `care_pathway 0064`). It is not a second store.

1. **Mapping.** Safety Plan and Enhanced observation → Safety plan / enhanced observation;
   psychiatric review → Psychiatric review; urgent medical review → Medical review; withdrawal
   monitoring, detox assessment, PAWSS, CIWA-Ar and COWS → Detox / withdrawal management; admission
   assessment → Inpatient admission; outpatient appointment → Outpatient care; emergency transfer and
   referral out → Referral / emergency transfer; safeguarding intervention → the new care-plan action
   **Safeguarding**, delivered under Psychosocial support. Several ticks for one action become one
   action carrying every task. Suicide Risk Assessment, Comprehensive Intake, Immediate emergency
   intervention and Other stay named tasks only.
2. **Decisions.** A recommended action is accepted at its recommended priority; one with no
   recommendation is added at the triage's final priority. An action the plan had declined is
   accepted again, and the decline stays in the signed version. A signed plan is never changed: the
   action is an accepted addition that the care-plan clinician signs into the next version. Its
   checklist steps go to the person the triage task was assigned to.
3. **Opening and closing.** The notification and My tasks open the screen where the work is done
   (the Interventions module, Inpatient Admissions, the intake, or the triage). A delivery recorded
   against the action puts its tasks in progress, and one that completes the action completes them.
   Signing the safety plan completes the client's open Safety Plan tasks. A psychiatric review is
   only ever completed with its coded outcome.
4. **FHIR.** The task stays an R4 `Task`, with `basedOn` naming the care-plan action (display only;
   the CarePlan is not in the triage bundle). The action is a `CarePlan.activity` on the episode's
   `CarePlan`. No new code system.

Reversibility: cheap. A link and new actions on draft plans are added. Signed triages and signed
care-plan versions do not change; reversing `0064` removes only the link.

### 2026-11-19 — admission: print, sign on paper, upload; change of admission type

On the owner's decisions of 2026-11-19 (mapping stated before building, §7), in Inpatient Admissions
step 2:

1. **Print → sign → upload.** A voluntary or involuntary application is printed for the applicant to
   sign. Uploading the signed copy (PDF, PNG or JPEG, ≤ 10 MB, content checked) records it as signed
   by the applicant (method `WET_SCAN`, the uploader as the person who captured it), in one
   transaction: an incomplete form is not signed and the upload is not kept. The witnessed electronic
   signature stays available. The medical recommendation is still signed in the system by the doctor.
2. **Signed copies of any statutory form** can be uploaded beside it (evidence only; a copy never signs
   a form) by clinical staff. They are stored in the one attachment store (`Attachment.legal_document`,
   and the admission when there is one), opened through the app, and removed only by the uploader or an
   Org Admin with a reason (archived, never deleted). Uploads, downloads and removals are audited with
   the file's SHA-256 and size, never its content (`legal_copies.py`).
3. **Change of type.** Until a status is in force, the application can be switched between voluntary
   and involuntary: an unsigned draft in one click, a signed one with a reason. The application and its
   recommendations are marked Withdrawn (`VOID`, with who, when and why); a signed form's content and
   signature never change. Once admitted, conversion applies instead.
4. **Print.** "For official use only" is printed only once the admitting officer has decided, so the
   copy the applicant signs carries no blank Admitted / Rejected boxes. A withdrawn form prints marked
   Withdrawn, as signed.

FHIR: the scan is a `DocumentReference` (the file as content) on the admission `Encounter` in its
`EpisodeOfCare`, R + PSY, with a `Provenance` for the signature; never sent to the SHR; not emitted
yet. VERIFY: a LOINC document type for a statutory admission form. Reversibility: cheap. Migrations
`client_registry 0027` and `care_pathway 0065` add a link and withdrawal fields; no signed form changes.

### 2026-11-19 — client attachments: preview in the record; copies by Org Admin approval

On the owner's decisions of 2026-11-19 (stated before building, §7):

1. **Attachments is a tab of the client record** (Snapshot · Timeline · Charts · Legal & consent · MSE ·
   Attachments · Journey): file-type icons (PDF / image), the document's name, category, who uploaded
   it and when, and a preview of the file in the page.
2. **Files are never opened by their storage address.** The API no longer returns the file URL;
   `attachments/<id>/preview/` serves it inline (audited VIEW).
3. **A copy needs an Org Admin's approval** — for every client attachment. Staff request a download /
   print with a reason; an Org Admin (never for their own request) approves — one download within 24
   hours — or declines with a reason (Org Admin → Download Requests). Org Admins download directly.
   `client_registry.AttachmentDownloadRequest`, append-only, RLS, classified administrative; every
   request, decision and download is audited (`attachment_access.py`). Access control, not clinical
   data: no FHIR resource.
4. **Statutory forms are filed with their names.** A form signed in the system (the recommendation, or
   an application signed electronically) is filed in the client's attachments as its signed PDF, as part
   of signing; an uploaded paper copy is renamed for the form ("… — DOC-… v1 — signed copy.pdf").
5. **Legal & consent is view-only** for statutory documents: Preview and filed copies open; no
   download, upload or removal there. Printing for signature and uploading stay in the admission flow.

A preview shown in the browser can still be saved or screenshotted by the viewer; the control is on
copies the system hands out, and every view is audited. Reversibility: cheap. Migration
`client_registry 0028` adds the request table; no record changes.

### 2026-11-20 — psychiatry: save and continue, sign last, assessments listed, amend never edit

On the owner's decisions of 2026-11-20 (amend design confirmed before building, §7):

1. **Save and come back.** Assessment, MSE, Formulation & diagnosis and Medication show only Save;
   the draft is one record, so a client sent to the lab is continued later. **Sign assessment** is
   only on Plan & Schedule, behind an in-page confirmation.
2. **A list, then a record.** The module opens on the client's assessments, newest first (initial,
   follow-up, amendment; headline diagnosis and medication count), with a draft in progress on top
   ("Continue"). Opening one shows it section by section (assessment, MSE, formulation &
   diagnosis, medication, the current plan & schedule) instead of disabled fields. Each plan action
   shows when and by whom it was added, when it was last delivered, every delivery (date, what,
   who) and a link to its Interventions module. The plain-text "Previous" tab is gone.
3. **Amend, never edit.** "Amend" opens a new draft filled from the signed assessment, with a
   required reason; signing it creates a new `ProgressNote` with `amends` → the original. The
   signed original is never changed. The list shows one card per assessment (its current version,
   tagged "Amended"); its versions are listed inside it, each openable as signed. Only its author or a holder of
   `clinical.cosign` may amend. Diagnoses and medication keep their own correction routes (entered
   in error; stop and re-prescribe). FHIR: DocumentReference `relatesTo` replaces + Provenance (not
   emitted yet). Never sent to the SHR.

Reversibility: cheap. Read-time views and additive notes; no signed record changes.

### 2026-11-20 — triage: a summary once signed, re-triage as a new version, triages listed

On the owner's decisions of 2026-11-20 (design stated before building, §7; no print or PDF on
this screen):

1. **Signed triage opens as its summary**, not as a disabled form: priority, who signed and when,
   the recommendation and decision, alerts, the tasks it raised, the re-checks since, and every
   answered section A–N (`triage/TriageSummaryView.tsx`, sections shared with the Documents view).
2. **Edit is a new version, never an overwrite.** "Edit" (the re-triage) asks why (required, stored as
   `TriageEncounter.retriage_reason` and copied to the next signed `TriageAssessment` as its
   `retriage_reason`, migration `care_pathway 0066`) and opens the v5 form filled from the last
   signed answers, without Section N actions or the signing decision, so tasks are never
   registered twice. Signing creates the next version; earlier versions are listed under
   Versions and open exactly as signed.
3. **Triages listed; New triage.** The client record's Triage tab lists every triage newest
   first as a table, with **New triage**, which opens a new arrival's triage straight away, without
   re-registering (POST `care/clients/<id>/triages/`, `services.start_new_triage`: idempotent on
   `client_request_id`; the client's details are untouched; an already open triage is returned
   instead of a second; a signed one is never reopened)
   (GET `care/clients/<id>/triages/`, read-only, audited as a client-record read): arrival time,
   priority, presenting concern, signer, "Re-triaged", re-check count, "In progress".

FHIR: unchanged — each version is its own QuestionnaireResponse with its Provenance; the summary
and list are read-time. Reversibility: cheap. Additive fields; no signed triage changes.

### 2026-11-20 — intake: listed, a summary once signed, Edit as the next version

On the owner's instruction ("do the same for intake … like for triage"): the client record's Intake
tab lists the intake (and an edit in progress, **Continue**); **Open** shows the signed intake as its
summary (key findings, then every answered section as question → answer, restricted fields withheld
by the client report's rules) with a Versions box and **Close**; **Edit** asks for the reason (required,
as in triage) and opens the next version, which `intake.open_draft` already clones from the signed
one. The reason is stored on that version (`IntakeAssessment.edit_reason`, migration
`care_pathway 0067`, POST `care/clients/<id>/intake/edit-reason/`), shown in Versions and the
summary, and signing a version 2+ without one is refused. The signed version is never changed.
GET `care/clients/<id>/intake/summaries/` (read-only, audited as a client-record read) serves the
summaries; the draft payload's `edited` is true only when the clone's content differs from what was
signed. Single coded answers in summaries (and the full client report) now show their served label,
not the raw code. FHIR: unchanged. Reversibility: cheap — read-time views; no signed record changes.

### 2026-11-20 — a signed psychiatric assessment completes the Psychiatric review action

On the owner's decisions of 2026-11-20 (billing and the review task decided before building, §7):
signing a psychiatric assessment records it once as a Psychiatry delivery in Interventions
(`psychiatry_module._record_delivery`; "Initial consultation", then "Psychiatric review"),
completes the client's open "Psychiatric review" care-plan action, and raises the facility's
Psychiatry charge when the Org Admin has priced it — as a signed psychotherapy note already does.
An amendment records nothing (it corrects a review already delivered). A psychiatric review
*task* that needs a coded outcome is not completed by this; the outcome is still recorded on the
task. In Interventions, a module whose care-plan actions are all completed is no longer shown as
recommended, and completed actions fold under "Completed (n)" below the open ones. Assessments signed before this
change are backfilled once by `manage.py backfill_psychiatry_deliveries` (delivery and action
completion, **no charges** — owner's decision: past visits may already be billed; `--dry-run`
lists first; re-runnable). Run it on each server after deploying. Completing any care-plan
action now also closes the client's open Section N tasks for it that were registered before tasks
were linked to actions (matched through `triage_care_plan.TRIAGE_TO_PLAN`; never a task that needs
a coded outcome); the same command closes them for actions already completed. FHIR: the
delivery is the existing InterventionRecord (Procedure) mapping. Reversibility: cheap — a
delivery and its charge can be voided with a reason; no signed record changes.

### 2026-11-20 — the Psychiatry list: clients psychiatry was asked to see

On the owner's decision of 2026-11-20: the psychiatrist's client list (`psychiatry_module.candidates`)
no longer lists every client with a signed triage or intake. A client is listed only while there is
psychiatry work: an open psychiatric review task (Section N routine / urgent / withdrawal, or a
review request awaiting its coded outcome), an open "Psychiatric review" care-plan action in an open
episode, a booked psychiatry session, or a draft assessment. "Why here" names that request. Once the
assessment is signed and none remains, the client drops off; a new request or booked review brings
them back. Signed assessments stay in the client record. Not clinical data capture — no FHIR change.
Reversibility: cheap (a read-only list).

### 2026-11-20 — the withdrawal review's outcome is chosen when the assessment is signed

On the owner's decision of 2026-11-20: when a client has an open psychiatric review for withdrawal
(triage spec item 10, coded outcome per 2026-10-29), the "Sign the psychiatric assessment?" card
asks "Withdrawal review — what was decided?" with the served `psychiatric-review-outcome` options
and an optional note. Signing needs a choice; the assessment is signed and the review completed with
that outcome in one transaction (`psychiatry_module.sign_workspace`), or neither. The review banner
says the outcome is recorded on signing; there is no separate step. The triage "Psychiatric review"
task (completed by status) is closed by signing, for requests raised before the assessment. FHIR:
unchanged — `Task.output` carries the outcome with its Provenance. Reversibility: cheap.

### 2026-11-20 — Withdrawal management on its own page; scores and completion update the record

On the owner's decisions of 2026-11-20 (billing decided before building, §7): Interventions →
Withdrawal Management (and any task link to it) opens `/clinical/withdrawal/<client>`, a page of its
own with Close. It shows one status line (substance, suggested scale, last score and band, next due
or overdue, care-plan state), the suggested scale with **Score now** and the trend, history folded
away, the benzodiazepine notice only when it applies, and one short line that scoring is not dosing
guidance. Saving a withdrawal score (context `WITHDRAWAL`) completes the client's open task for that
scale (CIWA → `ciwa_ar`, COWS → `cows`, PAWSS → `pawss`) and puts withdrawal monitoring in progress
(`withdrawal.score_recorded`). **Withdrawal management complete** (POST
`care/clients/<id>/withdrawal/complete/`) records one delivery that completes the "Detox / withdrawal
management" action and its tasks and raises the facility's charge when priced. Tasks that need a
coded outcome are never touched. FHIR: scores are the existing Observations, the delivery the
existing Procedure mapping. Reversibility: cheap — a delivery and its charge can be voided.

### 2026-11-23 — an episode's open work ends with it

On the owner's decision of 2026-11-23 (design stated before building, §7), after a transferred client
still showed "In triage", 18 open tasks, care-plan decisions waiting and recommended modules:
recording an episode outcome (`records.close_episode`) now ends the work still open inside the
episode (`episode_close.py`), in the same transaction.

1. **Tasks.** Open tasks (initiated / in progress) of the episode, its triage or its care-plan actions
   become **Cancelled** (`CareTask.status` `CANCELLED`, R4 `Task.status` `cancelled`) with who, when and
   "Episode ended: <outcome>". A task that needs a coded outcome is cancelled, never given one. A
   cancelled task cannot be changed or reopened, and only an episode's close cancels a task.
2. **Triage.** An unsigned triage becomes **Ended unsigned** (`TriageEncounter` `ENDED_UNSIGNED`, R4
   `Encounter.status` `finished`). Its draft answers are kept and it can no longer be signed.
3. **Care plan.** A draft plan stays an unsigned draft. Once its episode has ended, the plan is
   read-only (`services.writable_care_plan` refuses changes) and Interventions recommends nothing.
   A returning client starts a new episode with a new plan.
4. **Shown first.** Outcomes → Discharge lists what recording the outcome will end, and asks for
   confirmation. Each row change is audited by the model signals, plus one
   `EPISODE_OPEN_WORK_ENDED` entry on the episode with the counts.
5. **Earlier episodes.** `manage.py end_open_work_of_closed_episodes` (`--dry-run` first; re-runnable)
   applies 1 and 2 to episodes closed before today. Run it on each server after deploying.

Signed records never change. Reversibility: cheap. Migration `care_pathway 0068` adds a status and
the cancel / end fields; nothing is deleted, and a cancelled row keeps everything it held.

Still open for the owner: whether an admission should need a signed triage and a signed care plan
first. Mathew was admitted, discharged and transferred with neither.
*Care-plan half answered 2026-11-27 (cont.) item 4, admission gate; the signed-triage half is still open.*

### 2026-11-24 — "Deliver psychotherapy" permission

Until now any signed-in user could start a course of therapy, write and sign a psychotherapy session
note, or record a group psychotherapy session; only reading a note was restricted. A new organisation permission,
`clinical.psychotherapy.deliver` (`therapy.DELIVER`), is now required to start therapy, set its
confidentiality agreement or planned sessions, start, write, sign or amend an individual or family
session note, and confirm or correct a session in the **Group psychotherapy** category (moving a
session into or out of that category included). The other group categories (psychoeducation,
spiritual wellbeing, physical fitness, …) are run by any clinical staff (`clinical.care.record`), as
before; the category list offers Group psychotherapy only to holders. It is given to Clinical Psychologist/Therapist,
Therapist, Counsellor, Clinical Supervisor and Supervisor (migration `accounts 0029`, the starting
definitions and every organisation's copy). An Org Admin can give it to any other role; Org Admin
itself does not hold it. Reading a note is unchanged (`psychotherapy.can_read`: author and care team);
the permission opens no content by itself.

The clinical sidebar shows Individual and Family Psychotherapy only to holders; Group Psychotherapy
stays for all clinical staff. `my-profile` now returns the
permission codenames held at the working branch for that purpose; hiding a menu is convenience, the
server refuses the action regardless. Not clinical data capture, so no FHIR change.

Reversibility: cheap. No record changes; signed notes and their authors are untouched. Staff in other
roles who were writing session notes lose that until an Org Admin grants the permission to their role.

### 2026-11-24 — accommodation types, rooms, bed stays and nightly bed-day charges

On the owner's decision of 2026-11-24 (mapping stated before building, §7): each inpatient bed
carries an accommodation type (shared bed, shared room, private room, or an organisation-defined
type) so a night in it is priced at that type's rate.

1. **Types and tariff.** An `AccommodationType` is the organisation's own, named by the Org Admin
   and retired (never deleted). Each has its own tariff line "Bed-day — <name>" on the Service
   Tariff page; the Org Admin sets its rate. No price is invented — an unpriced type raises an
   unpriced charge, shown as "No rate configured" like any other service.
2. **Where a bed sits.** A `Room` belongs to a ward and may set a default accommodation type. A bed
   may sit in a room; its effective type is its own, else its room's. A bed with no effective type
   records the night but raises no charge, so it can be shown as missing.
3. **Stays and nights.** Admission opens a `BedStay`; transfer closes it and opens the next;
   discharge closes the last. Every facility midnight a client spent in a bed is one `BedNight`
   (unique per admission and night, idempotent, caught up by the hourly `charge-bed-nights` beat
   job) and raises one bed-day charge at that moment's rate and the bed's then-effective type. A
   discharge recorded earlier than nights already counted voids those nights' charges unless the
   charge is already invoiced. Current admissions at migration time get an open stay starting at
   migration time — no back-charges.
4. **Billing.** Consecutive bed-nights at the same type and rate are shown as one invoice line with
   the night span; the underlying ChargeItems remain one per night.
5. **FHIR (not emitted yet).** Ward / room / bed → R4 `Location` (`physicalType` wa / ro / bd). A
   stay → `Encounter.location` with its period on the admission Encounter (class IMP, in its
   `EpisodeOfCare`). A bed-day → `ChargeItem`. The accommodation type is a local code. Never sent
   to the SHR.
6. **VERIFY:** a published code set for accommodation / bed type; `Location.physicalType` codes as
   used for ward/room/bed in the target IG; `ChargeItem` profile/binding for a bed-day in Kenya
   Core / DHA if any. Until confirmed, the type stays a local display code and nothing is emitted.

Reversibility: cheap. Additive models, RLS-scoped and branch-scoped through the admission. No
signed record changes; no back-charges. Reversing removes only stays/nights/charges that have not
been invoiced or referenced.

### 2026-11-26 — each organisation's own tariff and insurers; the platform service catalogue

On the owner's decisions of 2026-11-26 ("do all", after the price schedule workbook was checked
against the 2026-11-24 importer and the per-organisation design was recommended): prices are each
organisation's own. The workbook is a guide to the services the system may offer, not a price list
for everyone.

1. **Platform service catalogue** (`care_pathway.ServiceCatalogueItem`, Super Admin → Service
   Catalogue). Services by name, category and, for a medicine, name and strength. **No price, code
   or remark.** Seeded by `care_pathway 0071_seed_service_catalogue` from `care_pathway/service_catalogue.json` (149
   services, the workbook's Out of pocket sheet by name only). Lines that name a particular partner
   facility (German Medical Center, Mary Help, Avenue Hospital, CAfRIC transport) were left out.
   Super Admin adds, edits and retires entries. Entries are never deleted. Not tenant data.
2. **Each organisation's tariff** (Org Admin → Service Tariff).
   - **Add from catalogue** ticks services onto the organisation's own `BillingService` lines,
     linked by `catalogue_item` and **unpriced** until the Org Admin sets a price.
   - **Add a service** writes a line that is not in the catalogue.
   - Nothing is copied into an organisation automatically, and no organisation sees another's lines
     or prices.
3. **Each organisation's insurers** (`insurance_claims.Insurer`, RLS; Org Admin → Service Tariff →
   Insurers). The Org Admin adds, renames and retires (never deletes) the insurers they work with.
   - Each insurer gets its own rate column (`ServicePayerCode`, payer `INSURER` + `insurer`).
   - Registration offers the organisation's active insurers when the payer is Private insurance or
     SHA + private insurer (`Patient.insurer`); any other payer clears it.
   - Migration `insurance_claims 0010` moved the 2026-11-24 CIC / AAR rate rows onto an insurer of
     that name in each organisation that had them (reversible).
4. **Charging** (`care_pathway/pricing.py`, at every place a charge is raised: interventions,
   admission, discharge, bed-days).
   - A client registered with an active insurer is charged that insurer's active rate for the
     service where one is set.
   - Otherwise, and for every other client, the out-of-pocket rate applies. With neither, the
     charge is unpriced, as before.
   - `ChargeItem.priced_for` records the insurer, so a later change of payer never reprices a
     charge. The invoice says "<insurer> rate" beside such a line.
   - A Private client's claim is addressed to their insurer (`InsuranceClaim.insurer`) and uses
     that insurer's codes. SHA + private insurer is still claimed from SHA first (coordination of
     benefits not modelled).
5. **Import one organisation's own workbook** (`manage.py import_price_schedule --file <xlsx> --org
   <slug> [--dry-run] [--update-existing]`; rules in `care_pathway/price_schedule.py`). For a
   facility whose prices really are in a workbook (CAfRIC's). One named organisation only.
   - The "Out of pocket" sheet gives lines and prices. Every other sheet is one insurer, named by
     the sheet, and is added to that organisation's insurers.
   - Lines are linked to the catalogue by name. Every row it cannot take as written is listed, on
     a dry run too.
   - Without `--update-existing`, existing values are kept and only blanks are filled.
   - Workbook codes are stored only when one row carries them (the sheet reuses 84–105).
   - A description under several Service headings is one line each, "<description> — <Service>".
     The same item at two prices is imported for neither and listed.
   - A row with no Sales Price is unpriced; Cost is never used as the price.
   - An insurer row that names no cash line becomes an insurer-only line with no cash price.
     "Free" is 0; "TBD" sets no rate and is listed.

FHIR (not emitted): an insurer is an `Organization` (type `ins`) as `Coverage.payor`. A tariff line
is a `ChargeItemDefinition`, an insurer rate one of its `propertyGroup`s applicable to that payer,
and the price charged `ChargeItem.priceOverride`. Billing configuration, not clinical data: no
`EpisodeOfCare` hook. Insurer codes (`payer_code`) stay blank until taken from each insurer's own
tariff (§6).

Reversibility: cheap. Additive (`care_pathway 0069_servicecatalogueitem`, `0070_chargeitem_priced_for_catalogue_link`,
`0071_seed_service_catalogue`, `insurance_claims 0009–0010`,
`client_registry 0029`). Charges already raised keep their price. A line can be repriced or retired,
and an insurer retired, at any time.

### 2026-11-26 — clinical writes need a clinical role; v3 Client History retired

On the owner's instruction ("work on … any gaps that you may find in the system"), after a read-only
gap review. `care_pathway/access.py` (2026-11-08) says a clinical write needs `clinical.care.record`,
but many endpoints only checked that someone was signed in, so front desk or billing staff could
record clinical content. Now:

1. **Clinical staff only** (`clinical_only()` / `access.require`):
   - MAR dose recording, effects and scheduling (client record and `ipd/mar`).
   - Allergies, including verify, refute and bulk-confirm.
   - Medication history.
   - Restrictive practice: start, check, end and debrief.
   - Observations: levels, entries, vital sets and handover.
   - Outcome scores and withdrawal "unable to score".
   - Safety plan saves, nursing care plan, MDT, the discharge checklist and new episodes.
   - Triage start, draft and Section N tasks; opening a psychiatry review.
   - OAT referral and client-record lab orders.
   - The statutory legal forms: application, edit, sign, amend and recommendation.
   - Encounter close and entered-in-error.
   - Nursing notes and admission edits.
   - Care-plan action create and edit.
2. **Laboratory work** needs clinical staff or `laboratory.results.validate`. This covers lab orders,
   specimens and results (both paths) and opening a visit to order against. A result or specimen
   can't be moved to another order.
   - `access.require` now accepts a tuple of permissions, any one of which is enough.
3. **Pharmacy stores and stock batches** need `pharmacy.dispense` or an Org Admin.
4. **Wards and beds**:
   - Creating one needs an Org Admin.
   - Wards, beds, rooms, stores and stock are never deleted (`NoHardDeleteMixin`). Deleting a used
     one gave a 500 before.
5. **Fixed once recorded:**
   - Nursing notes are added, never edited.
   - An admission's time is fixed once admitted, because bed-nights are counted from it.
   - An attachment's client, admission and file can't be changed by PATCH. A wrong file is
     archived and the right one uploaded.
   - A care-plan action's status can't be set directly. It follows its deliveries (2026-11-18 / 11-20).
6. **Audited reads.** These reads are now VIEW audit entries:
   - the triage FHIR export (now also clinical only);
   - lab orders, specimens and results;
   - clinical review and supervision requests. Those two lists are open only to clinical staff, or
     to whoever manages the supervision queue.
7. **Licence check.** A psychotherapy note amendment needs a current practising licence, as signing does.
8. **v3 Client History retired.**
   - `mhp/biopsychosocial-assessments`, `substance-use-entries` and `review-of-systems` are
     read-only archives. The signed v5 intake is the one intake store (§5).
   - `/clinical/patient` and `/clinical/client-history` redirect to the registry.
   - The unused pages (Client History, the old client workspace, OutpatientCarePage) are deleted.

Behaviour change: a user without a clinical role who was recording any of the above now gets
"Only clinical staff can record this." An Org Admin can add the permission to that role.

Not yet done (found in the review, each needs a decision or a screen):
- Pharmacy dispensing needs stores and stock, and there is no screen to receive stock yet
  (receiving built 2026-11-30, below).
- Several backend routes have no screen: cost centres, pre-authorisations / e-claims /
  remittances / payer codes, disclosures, care-team router, client billing summary.

FHIR: unchanged. Reversibility: cheap. Access checks only, and no record changes.

### 2026-11-26 — CITRAMAC subscription billed by branches, private rooms and shared rooms

On the owner's decisions of 2026-11-26. This is the organisation's subscription to CITRAMAC, not
patient billing (`apps/tenancy/subscription_billing.py`).

1. **Price = base + per unit.**
   - The plan keeps its monthly base fee and has three monthly rates, set by Super Admin only:
     per active branch, per private room, per shared room.
   - No rate is seeded. A blank rate charges nothing and the statement says "No rate set".
   - Every rate change is audited.
   - An annual cycle is 12 × monthly. Nothing is prorated.
2. **Room class on each accommodation type.**
   - The Org Admin sets each type's class (Ward & Bed Management → Accommodation types and rooms):
     Private room, Shared room, Shared bed / ward bay (not a room, never charged) or Unclassified.
   - Existing types, the seeded defaults included, start Unclassified.
   - A room counts by its own type's class, and only while its ward's branch is active (or the
     ward has no branch).
   - An unclassified room is listed by name and never charged.
3. **Statement at period start.**
   - `SubscriptionStatement` is append-only and RLS-scoped. It freezes the period, plan, counts,
     rates, lines, total (KES) and when the counting was done.
   - The daily lifecycle job issues it, or Super Admin issues it now.
   - A correction is a new statement replacing the latest one, with a reason. A statement is
     never edited.
   - Super Admin sees each organisation's usage and statements. The Org Admin sees its own,
     read-only. Statements print on the CITRAMAC letterhead and every opening is audited.

Migrations `tenancy 0027`, `ipd_ward 0011_accommodation_type_room_class`. Not clinical data, so no FHIR resource. Reversibility:
cheap, because the changes are additive. Owner action: classify each organisation's accommodation
types and set the plan rates. Until then no room or branch is charged.

### 2026-11-26 — drawn, witnessed signatures beyond consents; clinician specimen signature

On the owner's decisions of 2026-11-26. These are stored like the 2026-11-13 consent signatures:
`PartySignature`, append-only, bound to the SHA-256 of the content signed, the staff witness always
present, and the image only as a fingerprint in the audit trail.

1. **Mental Health Act applications and the written notice to leave.**
   - The applicant draws their signature. That is the client, a guardian for a minor, or the
     related person for an involuntary application (new local role `applicant`).
   - The "signed in my presence" tick-box is refused for these forms.
   - Print → sign → upload stays.
   - An applicant who can't sign on screen uses the paper route. The legal configuration names
     nobody who may sign on their behalf.
   - The filed PDF and the print show the signatures.
   - The medical recommendation is still signed by the doctor's authenticated click.
2. **Safety plan.** Signing a version needs the client's drawn signature, or "unable to sign" with a
   reason, plus the clinician as witness.
3. **Leaving against medical advice** (`against_advice.py`).
   - The client acknowledges against the facility's own wording (new Consent wording type
     `DISCHARGE_AGAINST_ADVICE`).
   - The client signs, or the clinician records "unable" or "refused" with a reason, witnessed.
   - With no wording, nothing can be signed, and the discharge is never blocked.
   - Each attempt is its own record. FHIR: a `Provenance` on the admission Encounter in the
     discharge bundle.
4. **Clinician specimen signature** (My profile → Your signature).
   - Each new drawing is a new version, and old ones are kept.
   - A document prints the specimen in use when it was signed, as "Signed electronically by …
     at …". Without one it prints the name only.
   - Signing never waits for a specimen.

Migrations `accounts 0030`, `care_pathway 0072_against_advice_acknowledgement`, `documents 0006`.

VERIFY:
- ISO-ASTM E1762 signature-type codes.
- With legal counsel: that a drawn, witnessed signature meets Kenyan requirements for statutory
  applications, notices and the AMA acknowledgement. No statute is cited.

Reversibility: cheap. Additive, and forms signed before today keep their method.

### 2026-11-27 — care plan goals; one responsible clinician per action

On the owner's decision of 2026-11-27 (mapping confirmed before building, §7), after a gap review
against the "Care Plan, Interventions and Clinician Assignment" design. This reverses item 5 of
2026-11-18 ("goals are no longer captured"): the care plan states what the client should achieve,
and every action says which goal it serves and who delivers it.

1. **Goals** (`care_pathway.CarePlanGoal`, `care_plan_delivery.py`). Each goal has an area from the
   served `care-plan-goal-category` value set, the clinician's description, an optional expected
   outcome and a target date. A draft goal can be edited or removed. A goal signed into a plan version
   is never edited: it is ended with a coded outcome (`care-plan-goal-outcome`) and a reason, and a
   new goal is added. The old `CarePlan.goals` / `goal_items` stay as they were and are no longer
   written.
2. **Who delivers each action.** `CarePlanActivity` names the goals it works towards (one or more),
   **one responsible clinician**, others taking part, a frequency (`care-plan-frequency`) and
   optionally the number of sessions planned. Being on the care team does not make anyone
   responsible for an action.
3. **Scope of practice.** The responsible clinician must be clinical staff at the episode's branch
   who holds what the action needs: a prescriber (`clinical.medication.prescribe`) for psychiatric
   and medical review, `clinical.psychotherapy.deliver` for psychological therapy and family
   intervention, `clinical.care.record` otherwise (`care_plan_delivery.SCOPE`). The picker offers
   only those people and the server refuses anyone else.
4. **Signing** now needs at least one goal, and every catalogue action linked to a live goal with an
   eligible responsible clinician. The signed version records the goals and who delivers what.
   Signing gives the action's unassigned checklist steps to its responsible clinician. A Section N
   task's assignee becomes responsible for the action it starts.
5. **Reassignment.** Before signing, whoever may write the plan sets it. A signed action is
   reassigned only by the episode's care coordinator, a holder of `clinical.care_team.assign` or the
   Org Admin, with a reason. Its open checklist steps move with it. Every change to goals or
   assignment is an audit event (`CARE_PLAN_GOAL_*`, `CARE_PLAN_ACTION_ASSIGNED`), and the new
   clinician is told in-app.

FHIR R4 (not emitted yet): a goal is a `Goal` (subject = the patient, category, description,
`target.dueDate`, lifecycleStatus), referenced from `CarePlan.goal`. An action is a
`CarePlan.activity` whose `detail.goal` names its Goals, `detail.performer` the responsible clinician
then the participants, and `detail.scheduledTiming` the frequency. VERIFY: SNOMED CT codes for the
goal categories before any are emitted. Until then they are local codes.

Reversibility: cheap. Additive (migration `care_pathway 0070_care_plan_goals_and_delivery`). Plans signed before today have no
goals and keep their versions. Their next signature needs goals.

**Phase 2, same day — the work reaches the person responsible.**

6. **My Tasks** lists every open action of a signed plan, in an open episode, that the clinician is
   responsible for ("You are responsible"), with its goals. It opens the Interventions module that
   delivers the action. The dashboard's My work shows "Interventions I'm responsible for": to start,
   in progress (at least one delivery recorded) and completed.
7. **Interventions** shows each action's responsible clinician and goals on its row, and frequency
   and sessions delivered of planned in its details.
8. **Booking an action's sessions.** Any signed action with a responsible clinician can book a
   session from its row in Interventions (`care_plan_delivery.book_session`). It is an Appointment
   with that clinician, linked to the action (R4 `Appointment.basedOn` the CarePlan activity), reason
   `CARE_PLAN_SESSION` (new `follow-up-reason` code, migration `care_pathway 0071_care_plan_session_reason`). It is idempotent
   on `client_request_id`, goes through the existing appointment messages, and is audited
   (`CARE_PLAN_SESSION_BOOKED`). Psychiatry and psychotherapy keep their own booking.

Reversibility: cheap. Read-time views, plus appointments that can be cancelled as usual.

**Phase 3, same day — review cycle and progress** (`care_plan_review.py`, migration
`care_pathway 0072_care_plan_review_and_progress`).

9. **Next review date.** A plan is signed only with a next review date after today
   (`CarePlan.review_date`). From that date, "Care plan review due" is in My Tasks for the episode's
   care coordinator, else whoever last signed the plan. Nothing is sent outside the app.
10. **Review.** A clinician records the decision (served `care-plan-review-decision`: continue,
    change, further assessment, prepare to close), a summary and the next review date
    (`CarePlanReview`, append-only, `CARE_PLAN_REVIEWED` audit). A review never edits a signed
    version: "change" is carried out by changing the plan and signing the next version, which keeps
    the earlier ones.
11. **Progress against a goal.** Any clinician records progress against a signed, open goal (served
    `care-plan-goal-progress`: improving, no change, worsening, achieved, not assessed) with what it
    is based on (`CarePlanGoalProgress`, append-only, `CARE_PLAN_GOAL_PROGRESS` audit). The latest
    entry is shown as the goal's current progress, with its history beneath. Ending a goal is
    unchanged.

FHIR R4 (not emitted yet): a review is a `CarePlan.note` plus a `Provenance`; progress is
`Goal.achievementStatus` over time. VERIFY: how the local progress codes map to HL7's
goal-achievement codes before any are emitted.

Reversibility: cheap. Additive. Plans signed before today have no review date and need one at
their next signature.

**Inpatient day and shift handover, same day** (mapping confirmed by the owner: per client;
acknowledgement "as health system standards" — `apps/ipd_ward/handover.py`, migration
`ipd_ward 0011_shift_handover`).

12. **Shift handover, one client at a time** (`ShiftHandover`). The outgoing nurse writes SBAR
    (Situation, Assessment and Recommendation required, Background optional) for a current
    inpatient and shift, signs it, and names the incoming nurse from the branch's clinical staff
    (never themselves). Licence check as for any clinical signature.
13. **Acknowledgement.** Only the named incoming nurse acknowledges it, optionally noting questions
    or the read-back. Signing does not wait for it, but an unacknowledged handover stays in the
    incoming nurse's My Tasks. **VERIFY** with the nursing lead: this follows common practice for
    structured handover (SBAR with acknowledgement / read-back). No Kenyan HMIS or regulator rule
    was found, and none is cited.
14. **Never edited.** A correction is a new handover for the same shift, with a reason, that
    supersedes the old one. A superseded handover can't be acknowledged. Sign, correct and
    acknowledge are audit events. The SBAR text (`sbar`) and the acknowledgement note reach the
    audit trail only as fingerprints. The table is classified as a mental-health record.
15. **Today** (Psychiatric Nursing): a read-time view of the client's day. It shows today's medicines
    due and booked sessions in time order, and each open care-plan action with who delivers it.
    Nothing is stored.

FHIR R4 (not emitted yet): a handover is a `Communication` (subject = patient, encounter = the
admission Encounter in its EpisodeOfCare, sender = outgoing nurse, recipient = incoming nurse,
payload = the SBAR parts) with a `Provenance` for the signature and the acknowledgement. It is
never sent to the SHR.

Reversibility: cheap. Additive; no signed record changes. Existing nursing notes are unchanged.

### 2026-11-27 (cont.) — closing the gaps against the care plan / interventions / assignment design

On the owner's instruction ("do all of them"), with the mapping stated before building and
confirmed ("continue"), §7. This adds the five items the earlier phases left open.

1. **New intervention types.** These are care-plan catalogue actions: Psychoeducation (delivered
   through Psychosocial support or Psychiatric nursing), Substance-use counselling (Psychosocial
   support or Withdrawal management; needs `clinical.psychotherapy.deliver`) and Sleep and
   functioning review (Psychiatric nursing or Appointments). Each is a `CarePlan.activity` with the
   same goal and responsible-clinician rules. VERIFY: SNOMED CT codes before any is emitted.
2. **Formulation and primary clinician on the plan.**
   - The plan shows the formulation from the latest signed psychiatric assessment (read-time, with
     author and date; it is amended there).
   - When there is none, the clinician writes a short formulation on the plan
     (`CarePlan.formulation`), signed with it. R4 `CarePlan.description`.
   - A **primary clinician** (`CarePlan.primary_clinician`, a prescriber at the branch) is required
     to sign (R4 `CarePlan.author`). It is audited `CARE_PLAN_PRIMARY_CLINICIAN_SET`.
   - The care coordinator and care team are edited from the plan's Overview with the existing
     component and permissions (one store: `EpisodeOfCare.careManager`, `CareTeamMembership`).
3. **One page per intervention** (`/clinical/clients/<id>/actions/<key>`, GET
   `care/clients/<id>/care-plan/actions/<key>/`, read-time, audited as a client-record read).
   - It shows the client, the approved plan (version, primary clinician, coordinator, review date,
     formulation), the goals it serves with their progress, what is expected (responsible, others,
     frequency, sessions, instructions, checklist), previous deliveries, sessions and recent signed
     notes (listed, not opened).
   - It links to the module where the session is documented.
   - Progress against a goal can be recorded there and tied to the clinician's own signed session
     note (`CarePlanGoalProgress.source_note`).
   - My Tasks opens this page for an intervention you are responsible for.
4. **Admission decided at the care plan (rule 8)** (`care_pathway/admission_gate.py`).
   - A planned admission needs the episode's care plan signed with "Inpatient admission /
     residential care" accepted.
   - It goes ahead without one (rule 7, care never delayed) when the admission is an emergency
     (priority EMERGENCY or clinical priority RED), when it is involuntary (admission type or the
     episode's active legal status), or when an admitting officer (`clinical.admitting_officer`)
     gives a written reason.
   - In those cases the action is added to the draft plan for its next signature, and
     `ADMISSION_WITHOUT_SIGNED_PLAN` records the basis and reason.
   - Past admissions are untouched.
5. **Inpatient day** (`ipd_ward/ward_day.py`, migration `ipd_ward 0012`).
   - **Nurse per shift** (`ShiftAssignment`, R4 `CareTeam.participant` with the shift as period): a
     change ends the old row and adds a new one. The next shift's nurse is offered as the handover
     receiver.
   - **Scheduled ward activities** (`WardActivity`, R4 `Task`): time, activity (served
     `ward-activity`), assigned clinician (in scope for the linked care-plan action) and the action.
     They are marked done, not done or cancelled, with a reason for the last two. What was done is
     documented in the delivering module, so there is no second clinical store. Today's activities
     are in the assignee's My Tasks. Both tables are classified as mental-health records, and every
     change is audited.

Reversibility: cheap. Additive (migrations `care_pathway 0073_care_plan_primary_clinician_formulation`, `ipd_ward 0012`); no signed record
changes. The admission rule is a validation only and is removed by reverting `admission_gate`.
Plans signed before today need a primary clinician at their next signature.

6. **Completing an action** (POST `care/clients/<id>/care-plan/actions/<key>/complete/`,
   `care_plan_delivery.complete_action`).
   - **Complete this action** on the intervention page closes any signed action with a summary of
     what was achieved. It is used by the responsible clinician, the primary clinician, the care
     coordinator or a care-team assigner.
   - It is needed because a psychotherapy or family-therapy delivery is a signed session note,
     which never completes an action.
   - The summary is a signed care-plan note on the action (the existing store). Open checklist steps
     and triage tasks close with it, and it is audited as `CARE_PLAN_ACTION_COMPLETED`.
   - R4: `CarePlan.activity.detail.status` `completed`.
   - When every planned session has been delivered, Interventions says so and stops offering
     booking, but never closes the action by itself.
   - Completing the **last open action for a goal** asks for that goal's outcome in the same form
     (Achieved, Partly achieved, Not achieved, No longer relevant, or Keep the goal open), and
     ends the goal with it. A finished plan never leaves goals silently open.

7. **Modules communicate** (owner: "this is a system and things should be communicating").
   - A delivery recorded from a module (a signed psychotherapy or family-session note, a
     psychiatry or withdrawal workflow) links itself to the client's one open, signed action that
     the module delivers (`care_plan_delivery.action_for_module`). It is never guessed when there
     are two, never done for group entries, and never overrides a clinician who chose "Not linked"
     in the delivery form.
   - An action with planned sessions completes itself when that many deliveries are recorded. Its
     tasks and My Tasks entry close, and it is audited with the basis.
   - A signed goal whose actions are all completed appears in the primary clinician's (else the
     coordinator's) My Tasks as "Record the outcome of goal …". The outcome is clinical, so it is
     asked, never set.
   - When every action and goal is done, the same person sees "Ready for discharge — record the
     episode outcome", linking to Outcomes.

Not built, by design: Outpatient / Inpatient tabs on the care-plan screen (one job per screen —
the inpatient parts stay in their own modules, linked from the plan and the intervention page);
CP- / INT- reference numbers (the plan's version and the action name identify them).

### 2026-11-30 — pharmacy stock receiving

On the owner's instruction ("do the pharmacy stock receiving screen"), closing the 2026-11-26 gap
"there is no screen to receive stock yet":

1. **Receiving a delivery** (Pharmacy & medication → Stock & receiving, `/clinical/pharmacy/stock`;
   POST `pharmacy/receipts/`, `apps/pharmacy/receiving.py`). One delivery is one append-only
   `StockReceipt`: store, supplier, the supplier's delivery note or invoice number, date received
   (not in the future), optional note, who received it. Each line (medicine from the same drug index
   prescriptions use, batch, expiry, quantity) adds to that store's batch or opens it, and writes a
   RECEIPT `StockMovement` linked to the receipt, so stock on hand is always explained by the ledger.
   All lines are taken or none. Refused: an expired batch, a batch already in the store with a
   different expiry, the same medicine and batch twice in one delivery. Idempotent on
   `client_request_id`, so a retry never receives a delivery twice. A delivery is never edited.
2. **Who.** `pharmacy.dispense` or an Org Admin, as for stores and batches. The page shows the
   store's stock on hand by batch (expired and expiring within 90 days flagged), recent deliveries,
   and "Add a store". The sidebar item is shown to holders of `pharmacy.dispense`.
3. **Branch scope.** Stock batches, movements and receipts now follow their store's branch, as the
   store already did (`branch_scope.py`). A store with no branch stays organisation-wide.

Inventory, not patient data: no FHIR resource, no `EpisodeOfCare` hook. Migration `pharmacy 0004`
(model + RLS). Reversibility: cheap — additive; no record changes.

Not done: correcting a delivery entered wrongly (built the same day, below), stock transfers
between stores, and stock-takes. The drug index (`NationalDrugIndex`) is still the open Kenya Core drug-coding item
from 2026-11-06; receiving uses whatever the index holds.

### 2026-11-30 — pharmacy stock adjustments and returns to suppliers

On the owner's instruction ("do the stock adjustment and returns endpoint next"), on the same
page (Stock & receiving) and the same ledger. `apps/pharmacy/adjustments.py`.

1. **Adjustment** (POST `pharmacy/adjustments/`, "Adjust" on a batch row). One batch, a reason, a
   signed quantity and what happened (required). Append-only `StockAdjustment` with one ADJUSTMENT
   `StockMovement`. The reason fixes the direction: a stock count correction or a delivery entered
   wrongly may add or take away; damaged, lost or stolen, and expired and destroyed only take away;
   expired and destroyed only for a batch that has expired. A delivery entered wrongly names that
   delivery, which must have brought the batch in. A wrong adjustment is undone by another.
2. **Return to supplier** (POST `pharmacy/returns/`). Supplier, their return or credit note number,
   date (not in the future), reason (expired or short-dated, damaged, recalled, not ordered / wrong
   item, other — other needs a note), optionally the delivery it came with, and lines (batch,
   quantity) from that store. Append-only `SupplierReturn`, one RETURN `StockMovement` per line
   (new movement type). All lines or none. Expired batches can go back; FEFO already skips them.
3. **Both:** stock never goes below zero (each batch is locked and checked first); idempotent on
   `client_request_id`; `pharmacy.dispense` or an Org Admin; never edited or deleted (GET and POST
   only); branch-scoped through the store; listed on the page as recent adjustments and returns.

Inventory, not patient data: no FHIR resource, no `EpisodeOfCare` hook. Migration `pharmacy 0005`
(models + RLS). Reversibility: cheap — additive; no record changes.

Still not done: stock transfers between stores (built the same day, below) and stock-takes (a
count is recorded today as one count correction per batch). Adjustments carry no second-person approval; add one if the owner
wants it for large or controlled-drug adjustments.

### 2026-11-30 — drug coding from Kenya Core; ingredients recorded by the pharmacist

On the owner's decision of 2026-11-30 (mapping confirmed before building, §7; option (a)), this
closes the open "drug coding from Kenya Core" item from 2026-11-06.

1. **Source.** Kenya Core 1.0.0's `generic-products-cs` (3,019 products, e.g. `GE10410` "Fluoxetine
   20 mg Oral Capsule") and `active-components-cs` (2,632 ingredients, e.g. `AC11351` "Fluoxetine"),
   read from the vendored package by migration `dha_interop 0011` — nothing typed in. The drug index
   (`NationalDrugIndex`) now has a `kind`: PRODUCT, INGREDIENT or LOCAL, with the CodeSystem URL and
   version for the first two. Entries that were already there stay LOCAL ("not nationally coded"),
   because signed prescriptions and stock point at them; none is matched to a national code by name.
2. **Prescribing** chooses a national product. A medicine with no national product is prescribed by
   ingredient, with strength and form in the dose. The package has no product for disulfiram,
   acamprosate or biperiden, so the medicine can't be restricted to products. Search matches every
   word, national products first. Stock receiving offers products and local entries only.
3. **Allergies** are coded by ingredient (`AllergyRecord.substance_code`, `client_registry 0030`), on
   the intake allergy record: "Code to ingredient". Existing and triage-reported allergies stay as
   text and show "Not coded" until a clinician codes them; a drug class (e.g. sulfonamides) has no
   ingredient code and stays text.
4. **Ingredients of a product** (Pharmacy → Medicine ingredients, `pharmacy.ProductIngredient`,
   `pharmacy 0006`, RLS). Kenya Core's product codes don't carry their ingredients, so the pharmacist
   (`pharmacy.dispense`, or an Org Admin) records them once per product for the organisation; the
   page lists medicines stocked or prescribed here that have none. A link is removed with a reason,
   never edited or deleted; every change is audited.
5. **Allergy check at prescribing** (`interventions.prescribing_checks`): a coded allergy matches by
   ingredient code (the medicine is that ingredient, or is linked to it), and the name match is kept,
   so no check is lost. Each match says which way it matched. "Not checked" now also says when a
   medicine's ingredients aren't recorded, or allergies aren't coded, so the match was by name only.
6. **FHIR.** `MedicationRequest.medicationCodeableConcept` carries the Kenya Core product or
   ingredient code with its CodeSystem and version (base R4: Kenya Core has no MedicationRequest
   profile); a local entry stays under `urn:citramac:national-drug-index`. The record-copy
   AllergyIntolerance carries the ingredient coding when coded, and now also `clinicalStatus` and
   `verificationStatus` (from hl7.fhir.r4.core 4.0.1) — it had neither, which fails base R4 invariant
   ait-1; HL7's validator found it. Examples in `dha_interop/fhir_examples/` (medication by product,
   by ingredient only, coded allergy, uncoded drug-class allergy) pass HL7's validator against the
   vendored package; `pharmacy/test_drug_coding.py` is in CI's conformance step and checks every Kenya
   Core drug coding in every example against the package.
7. **Not changed:** the SHR still sends no medications or allergies (2026-10-23).

Open for the owner:
- Kenya Core's AllergyIntolerance profile also needs `criticality` (low / high / unable to assess),
  which is not captured. It is not inferred from severity, so allergies are emitted as base R4, not
  against that profile. Capturing criticality is a clinical decision. *Closed 2026-12-04:
  criticality is captured.*
- SNOMED CT: Kenya is not a SNOMED International member (snomed.org/members, checked 2026-11-30);
  use needs an annual licence through SNOMED's MLDS. Every SNOMED CT VERIFY stays open until then.
- LOINC: waiting for the LOINC Table File from loinc.org (needs the owner's sign-in and licence
  acceptance). The 10-code LOINC stub (`dha_interop 0003`) is still in place. *2026-12-02: a
  46-code LOINC module confirmed against tx.fhir.org exists; the Table File wait still stands.*

Reversibility: cheap. Additive. Signed prescriptions and allergy records are unchanged; reversing
`dha_interop 0011` removes the loaded codes that nothing points at.

### 2026-11-30 — pharmacy stock transfers between stores

On the owner's instruction ("do the stock transfers between stores next"), on the Stock & receiving
page. `apps/pharmacy/transfers.py`, POST `pharmacy/transfers/`.

1. **One transfer** names the store it leaves, the store it goes to, the date (not in the future), an
   optional note, and lines (batch, quantity) from the sending store. It is recorded in one step:
   sent and received together, with no in-transit state. Each line is a TRANSFER_OUT movement on the
   source batch and a TRANSFER_IN on the same drug, batch number and expiry at the destination,
   opened there if it isn't already. Append-only `StockTransfer`; all lines or none.
2. **Refused:** the same store at both ends; a batch from another store or on two lines; an expired
   batch (return it or record it destroyed instead); more than is on hand (each batch is locked and
   checked first); a destination batch with the same number and a different expiry.
3. **Who and where.** `pharmacy.dispense` or an Org Admin. Both stores come through the caller's
   branch-scoped queryset, so stock moves only between stores the user can open; a pharmacist
   assigned to one branch can't send stock into another branch's store. A transfer is visible from
   either branch. Idempotent on `client_request_id`; never edited or deleted; a wrong one is undone
   by a transfer back.

Inventory, not patient data: no FHIR resource, no `EpisodeOfCare` hook. Migration `pharmacy 0007`
(model + RLS). Reversibility: cheap — additive; no record changes.

Not done: a dispatch-then-receive flow for transfers between distant branches (owner to say if
stock in transit needs tracking). Stock-takes: built the same day, below.

### 2026-11-30 — pharmacy stock-takes

On the owner's instruction ("do the stock-takes next"), on the Stock & receiving page.
`apps/pharmacy/stocktake.py`, `pharmacy/stock-takes/` (start, count, finalise, cancel).

1. **Start** a stock-take for a store; only one is open per store at a time (a second start returns
   the open one).
2. **Count blind.** The batches to count are listed without quantities, and the on-hand column on
   the page shows "—" while a stock-take is open. Once a batch is counted, the system's figure and
   the difference appear. The system's stock on hand at that moment is stored with the count
   (`StockTakeLine.expected`), so a dose dispensed after a batch was counted stays dispensed when the
   difference is applied. A batch can be recounted while the stock-take is open.
3. **Finalise.** Each difference becomes one stock count correction (`StockAdjustment`, reason
   COUNT_CORRECTION, linked by `stock_take`, note "counted X, expected Y"), through the same locked,
   never-below-zero path as a manual adjustment. All or none: a batch that would go below zero
   (dispensed from after counting) is named, to be recounted, and nothing is applied. Batches not
   counted are left as they were and listed, so a partial (cycle) count works.
4. **Cancel** with a reason; nothing is applied. Nothing is deleted. `pharmacy.dispense` or an Org
   Admin; branch-scoped through the store; every change audited.

Inventory, not patient data: no FHIR resource, no `EpisodeOfCare` hook. Migration `pharmacy 0008`
(models + RLS). Reversibility: cheap — additive; corrections are ordinary adjustments.

Not done: a batch found on the shelf that the system doesn't hold is received (or corrected against
its delivery), not added by the count.


### 2026-11-30 — pharmacy screens in the Org Admin console

On the owner's instruction, the Org Admin console has a **Pharmacy** group: Pharmacy Stock
(`/org-admin/pharmacy/stock`) and Medicine Ingredients (`/org-admin/pharmacy/ingredients`), the same
pages as the clinical workspace's (receiving, returns, transfers, adjustments, stock-takes; product
ingredients). An Org Admin could already do all of this on the server; the pages now recognise an
Org Admin as well as a holder of `pharmacy.dispense` (`pharmacyAccess.useCanManagePharmacy`), so the
controls show for them. The Auditor's console is unchanged. Not clinical data; no FHIR change.
Reversibility: cheap — navigation only.

### 2026-11-30 — reports as PDF, Excel and CSV

On the owner's request ("most of the reports have to be options like … csv, excel and pdfs"):
each report's existing print endpoint now also answers `?output=xlsx` and `?output=csv`
(`apps/documents/tabular.py`), and its screen offers **Download PDF / Excel / CSV**
(`DocumentActions` `formats`).

1. **Covered:** Clinical Report, NACADA NDO report, Operational overview (new print endpoint
   `care/reports/print/`, which also gives it a PDF), the Org Admin staff list, and pharmacy stock on
   hand (new `pharmacy/stock-items/print/?store=`, PDF too). Documents (invoices, statements,
   subscription statements, signed forms) stay PDF: they are documents, not tables.
2. **The files.** Excel: one worksheet per table plus "About" (organisation, branch, period, who
   compiled it, the report's notes). CSV: the main table, UTF-8 with a BOM so Excel reads it, with
   the branch and period on every row so it explains itself once it has left. The count reports
   are one long table: section, measure, category, value.
3. **Nothing new is disclosed.** Each file carries exactly what the screen and PDF show: counts
   withheld under the small-number rule stay "<5" / "withheld"; no names or identifiers are added.
   The staff list (staff emails) stays Org Admin only and is now audited on every opening.
4. **The NACADA spreadsheet is not NACADA's template.** Its About sheet says so: the facility's own
   layout of its indicators. NACADA's own XLS templates are still to be supplied.
5. **Safety.** Text that would start a spreadsheet formula (= + - @ tab CR) is written as text —
   apostrophe-prefixed in CSV, a string cell in Excel — never as a formula. Every download is a VIEW
   audit entry naming the format ("Excel download", "CSV download", "PDF download"). Library:
   `openpyxl==3.1.5`.

Not clinical data capture; no FHIR change. Reversibility: cheap — read-only outputs.

Open for the owner: whether patient-level lists (the client registry, the audit log) should be
downloadable as spreadsheets at all. They aren't today: a spreadsheet of identifiable mental-health
clients is the easiest thing in the system to lose.

### 2026-11-30 — payment is checked when a medicine or test is handed over, not when it is ordered

On the owner's decisions of 2026-11-30, after "no cleared payment method" blocked prescribing and lab
orders. Cause: the gate (`billing/gate.py`, from the old spec §7.10 "hard check at order creation")
wanted a paid invoice for the exact encounter, but the billing workspace's invoices carry no
encounter, payment can only be taken against an issued invoice, and medicines and tests were never
charged — so every self-pay, private-insurer, employer and waiver client was blocked, inpatients
included (a clinical-safety problem, §1).

1. **Ordering is never blocked by payment.** Prescribing and lab ordering (client record and LIMS)
   always place the order. Payment is checked when the pharmacy **dispenses** and when the lab
   **collects the sample** (`require_clearance`, 402 `PAYMENT_NOT_CLEARED` with what to do).
2. **Cleared** (`order_clearance`, first match): emergency override; inpatient (billed to the
   admission); SHA verified or a fresh active eligibility check; registered payer private insurer /
   SHA + private insurer with an active insurer; employer scheme; waiver; an approved
   pre-authorisation on the order's encounter; or the order's own charge paid.
3. **Self-pay.** Billing → **Orders awaiting payment** lists orders not yet cleared, dispensed or
   collected (last 30 days; finance, clinical, pharmacy and lab staff can see it). The cashier
   (`finance.manage`) adds an order to the client's bill — a `ChargeItem` linked to the order
   (`prescription_item` / `lab_order`, `care_pathway 0073_order_payment_links`), priced at the client's rate; a line with
   no price is refused — then generates the invoice and takes payment in the client's billing as
   usual. When the charge is paid, the order is cleared.
4. **Emergency — give now, bill later.** A senior clinician (`clinical.cosign`, current licence)
   records it with the clinical reason, once per order (`billing.PaymentOverride`, append-only,
   `billing 0005`, RLS, audited). The charge still goes on the bill.
5. **UI.** The prescribing panel shows how the client pays before an order and a payment pill on
   each order, with the override for seniors; the Pharmacy page shows the order's payment and
   disables Dispense until it is cleared; the LIMS page shows "Payment before collection" and
   disables Collect until cleared; messages say what to do and where.

Not clinical data capture; no FHIR change. Reversibility: cheap — additive fields and a new table;
no signed record changes. Behaviour change: clinicians can always order; pharmacies and labs now
wait for payment on self-pay orders, where before nothing could be ordered at all.

Both items first left open here were done the same day (below). A pre-authorisation already had
a screen: each claim line in the client's billing has Request pre-auth and the payer's decision.

### 2026-11-30 — medicines and tests charged when handed over

On the owner's instruction ("do all"), after the payment change above: medicines and lab tests were
never charged, so nothing an insured, inpatient or waiver client received reached their bill.

1. **Tariff lines know their medicine or test.** `BillingService.drug` / `.lab_test`
   (`care_pathway 0074`), one line per medicine / test per organisation. The cashier sets it while
   charging ("Use this line for … next time"), so the links grow as the price list is used.
2. **Charged at hand-over.** A cleared order (inpatient, SHA, insurer, employer, waiver, emergency)
   is charged automatically at its linked line: one charge per dispense record at the quantity
   dispensed (`ChargeItem.dispense_record`; an inpatient order dispensed many times is charged each
   time), one per collected sample. Priced at the client's rate (`care_pathway.pricing`). A self-pay
   order the client paid for upfront is not charged again.
3. **Nothing handed over goes unseen.** With no linked line nothing is charged, and the item is
   listed under Billing → Orders awaiting payment → **Handed over, not charged** (last 30 days) for
   the cashier to add.

Not clinical data capture; FHIR unchanged (a charge is the existing ChargeItem mapping, not
emitted). Reversibility: cheap — additive fields; a charge can be voided as any other.

### 2026-11-30 — laboratory orders, samples and results; named controlled-drug witness

On the owner's decisions of 2026-11-30 (mapping stated before building, §7), after a gap review of
medication and laboratory work. `apps/lims/workflow.py`.

1. **Priority and reason.** A lab order carries a priority (routine, urgent, ASAP, STAT — R4
   `request-priority`, served as `lab-order-priority`) and an optional reason as the clinician wrote
   it (`ServiceRequest.reasonCode.text`; no code is inferred). Both the client record's Labs module
   and the Laboratory page ask for them.
2. **Cancel.** An order with no result is cancelled with a reason (`ServiceRequest.status` revoked;
   who, when, why). A cancelled order can't have a sample collected or a result entered, and leaves
   the "Orders awaiting payment" list. Its charge is voided unless it is already on an invoice, which
   finance corrects.
3. **Rejected samples.** A sample the laboratory can't use is rejected with a reason from HL7 v2
   table 0490 (served as `specimen-reject-reason`; R4 `Specimen.status` unsatisfactory). The order
   shows "Sample rejected — recollect" until a new sample is collected. No result can be entered from
   a rejected sample. The order is charged once however many samples it takes.
4. **Corrected results.** A validated result is never edited. A correction is a new result that
   supersedes it, with a required reason (R4 `Observation.status` corrected). It goes through
   validation again. Until then the original shows "Correction awaiting validation". Afterwards the
   record shows the correction with the value it replaced. A correction always needs a prescriber's
   acknowledgement, whatever its flag.
5. **Four eyes.** Whoever entered a result can't validate it. A laboratory with one scientist on duty
   can't release results until a second person validates them (owner accepted).
6. **Results that need attention.** When an abnormal, critical or corrected result is validated, the
   clinician who ordered it and the client's care coordinator get an in-app notice (category "Lab
   result"; critical results get critical severity). The notice names the client and the test, never
   the value, and there is no email or SMS. The result also appears in the orderer's My tasks ("You
   ordered it") until a prescriber acknowledges it, even for a client outside their caseload. A
   normal first result notifies no one. The Laboratory page records the report's flag (Normal /
   Abnormal / Critical) instead of an "abnormal" tick.
7. **Named controlled-drug witness.** The MAR witness for a controlled drug is a member of the
   clinical staff who can open the admission's branch, picked from a list. It can never be the
   person giving the dose (`MedicationAdministration.witness`, migration `ipd_ward 0014`). R4: a
   `MedicationAdministration.performer` with function `witness` (`med-admin-perform-function`).
   Doses recorded before today keep the typed name only.

FHIR: lab resources (ServiceRequest, Specimen, Observation) and MedicationAdministration are still
**not emitted**. Test codes come from the 10-code LOINC stub (`dha_interop 0003`), which stays
unverified until the LOINC Table File is loaded (§6). The codes above, and their CodeSystem URLs,
were read from `hl7.fhir.r4.core` 4.0.1, not from recall. Because nothing is emitted, there are no
published examples (§3 item 8 stays open for lab work until LOINC is in place). Migrations
`lims 0005`, `care_pathway 0076` (value sets), `notifications 0007`, `ipd_ward 0014`.

Reversibility: cheap. Additive fields and rows. No validated result, signed record or dose already
given is changed, and a correction leaves the original in place.

Still open (offered, not chosen): **stopping a medication order.** Today an order can't be stopped.
Every order since admission stays on the MAR, and the pharmacy can still dispense it.
*Closed 2026-12-03 (stopping a medication order).*

### 2026-12-01 — notifications: simple cards, nothing clinical in a preview

On the owner's decisions of 2026-12-01 (review stated before building; "go with your recommendation"):

1. **What a preview shows.** A short title ("Intervention assigned", "Triage task assigned"), one line of
   what happened, then the client's name and the module ("Peter Doe · Care plan"), and the time. The
   intervention, task action, diagnosis or any clinical detail is never in a preview: it is seen only by
   opening the record, where that record's own access rules apply. The client's name and the module are
   stored as `Notification.subject_label` / `.module` (migration `notifications 0008`), shown in-app only,
   never by email or SMS.
2. **Links open the work.** A care-plan assignment opens the action's own page
   (`/clinical/clients/<id>/actions/<key>`), not the whole plan.
3. **Dropdown:** unread notices only (owner, same day); read ones are on the full page. **Notifications page:** search (`?q=`, title, text and client, the
   user's own notices only), Today / Yesterday / Earlier, the existing category filter and paging.
4. **Audit.** Opening a notice writes one VIEW entry (`NOTIFICATION_READ`, id and category). The general
   audit hook keeps a notification's title, text and client only as a hash
   (`sysadmin_audit.signals.MODEL_CONTENT_FIELDS`); before this it copied them in full.
5. **Not built:** an Archived state (owner: keep read / unread). A notification stays separate from its
   task: opening one never changes the task.

Not clinical data; no FHIR resource (a notice points at the existing `Task` / `CarePlan.activity`).
Reversibility: cheap. Two additive fields; existing notices keep their text. Still open: the legacy
`notify_supervisors_of_risk` task (no caller since the v3 MSE screen was retired) names the risk in its
text and links to a retired route.

### 2026-12-02 — platform feedback from staff; one table for Super Admin

On the owner's request: staff can tell the CITRAMAC team, honestly, what it is like to use the system.

1. **Giving it.** Any organisation staff member opens **Give feedback** from their profile menu (clinical
   workspace and Org Admin console). The form has name, role / designation, years of practice (0–70),
   an overall rating (1–5 stars, required), and three boxes: what works well, what needs improvement, and recommendations or issues to follow
   up. At least one box must be filled in. The name is the signed-in account and can't be typed, so
   no one can give feedback in someone else's name. The role is filled in from their roles and can be
   changed. The organisation and branch (working branch, else primary branch) come from the server.
   The page asks people not to name or describe a client. Sending asks for confirmation in a
   pop-up (Edit or Send); once sent, the form closes and a thank-you is shown. Past feedback is not
   shown back to the sender.
2. **Reading it.** Super Admin → **User Feedback** is one table of every organisation's and branch's
   feedback, newest first: date, who gave it, organisation, branch and rating, with organisation and
   branch filters, a search and paging (50 a page). Each entry opens on a page of its own
   (`/super-admin/feedback/<id>`) with the full text.
   Org Admins don't see it: it goes to the platform team.
3. **Store.** `tenancy.PlatformFeedback` (migration `tenancy 0028`): RLS, append-only (database
   trigger), never edited or deleted. `rating` (`tenancy 0029`) is null only on feedback sent
   before ratings were asked. The audit trail keeps the three text boxes only as a hash
   (`MODEL_CONTENT_FIELDS`), in case one mentions a client.

Product feedback, not patient data: no FHIR resource, no `EpisodeOfCare` hook. No spreadsheet export
(the free text could hold client details). Reversibility: cheap. Additive.

### 2026-12-02 — the wip branches' terminology brought into master: Kenya Core maps, LOINC module

On the owner's instruction ("I want all in master"), after the five `wip/agent-*` branches were merged
into master's history and deleted. Everything else on them was already in master in its later form
(ICD-11 import, psychotherapy chat, registration emergency arrival, Kenya Core drug and allergy coding,
regulator lists). Two pieces were not, and are now ported onto today's code:

1. **Local → Kenya Core maps** (`dha_interop/terminology/kenya_core_maps.py`). Each concept is named by
   its display and its code read from the vendored Kenya Core 1.0.0 package
   (`kenya_core.codesystem_coding_by_display`, which fails on a missing or shared display):
   - Medication route → `route-of-administration-cs` (Oral, IM, IV, SC, SL). Emitted in
     `MedicationRequest.dosageInstruction.route` beside the local `medication-route` code, only when
     the stored route text is a known route; the text is kept. Kenya Core has no MedicationRequest
     profile, so this is base R4.
   - Allergy severity ANAPHYLAXIS → `manifestation-cs` ANAPHYLAXIS, emitted as
     `AllergyIntolerance.reaction.manifestation` in the record copy, with the recorded reaction as its
     text. MILD / MODERATE / SEVERE are not emitted (R4 needs a manifestation beside a severity, and
     the free-text reaction is not coded).
   - Regulators → `kenya-regulatory-body`, with `licensing_body_extension()` for
     `Practitioner.qualification`. Practitioner is not emitted yet (2026-11-05), so nothing uses it.
     NACADA and Other have no Kenya Core concept and stay local.
2. **LOINC module** (`dha_interop/terminology/loinc.py`, `LOINC.md`): 46 codes (PHQ-9, GAD-7, AUDIT,
   AUDIT-C, DAST-10, PCL-5, C-SSRS screener, EPDS, MDQ, vital signs, glucose, document types, alcohol
   and drug-use history, the lab catalogue), each confirmed by `CodeSystem/$lookup` on HL7's
   tx.fhir.org: first 2026-11-09, again in full 2026-12-02 (same displays, all ACTIVE, LOINC 2.83).
   The five `dha_interop 0003` stub codes are still "Unknown code" and stay listed as unconfirmed;
   34789-8 is deprecated and listed as do-not-use. **Nothing emits these codes yet**: using one in a
   resource is a per-resource mapping decision (§7), recorded here when made. This does not replace
   the 2026-11-30 wait for the licensed LOINC Table File.

Examples: `medication-routine-national-product` now carries the coded route; new
`allergy-edge-anaphylaxis`. HL7's validator passes both; `test_terminology.py` checks every mapped
display against the package, LOINC's check digit, the route and manifestation output, and R4 validity.
Reversibility: cheap. Codings are added beside local ones; no record or signed document changes.

### 2026-12-03 — an episode stands alone; intake per episode; stopping an unsigned triage

On the owner's decisions of 2026-12-03: an episode of care stands alone. A new episode starts its
work afresh, and an ended episode is read as a record of its own (the per-episode history document
is the next step). Allergies, critical alerts, clinical findings and active medicines follow the
client, not the episode.

1. **Intake per episode** (`intake.episode_intakes`). The intake list, the draft, signing and the
   journey status use the current (open, else latest) episode's intake only. A new episode starts
   version 1, prefilled from that episode's triage. History sections (mental health, medical,
   family, developmental, trauma, education, social, culture, forensic) are prefilled from the last
   intake signed in an earlier episode, each field marked "carried from previous episode's intake"
   for the clinician to confirm. Presenting concern, symptoms, risk, substance use, MSE,
   formulation and impressions start blank. The medication list and allergies are the client's
   shared lists, as before. An intake saved without an episode belongs to the client's first one.
   FHIR: unchanged (QuestionnaireResponse on the episode's Encounter).
2. **Stopping an unsigned triage** (POST `care/clients/<id>/triages/<id>/end/`, clinical staff, a
   reason required). It becomes Ended unsigned, keeps its draft answers, and can no longer be
   signed or edited; audited `TRIAGE_ENDED_UNSIGNED`. Before this, only closing the episode ended
   one. R4 `Encounter.status` finished, as for an episode close.
3. **A triage overtaken by an admission.** A triage still open from before the client's latest
   admission no longer sets the client's status or puts them in the triage queue. After discharge,
   while the episode is open, the Clients list shows "Discharged from inpatient".
4. **Discharge form.** Readiness items are asked only for a discharge home and only where they
   apply (naloxone for opioid use; the safety plan when self-harm risk is active, served as
   `context.readiness_items`). A "Still to do" list beside Sign names what is missing and Sign waits
   for it. The rules that block signing are unchanged.

Reversibility: cheap. No signed record changes; the intake change only scopes reads and new drafts.

**Same day — the episode on every record, and the episode record.**

5. **Every clinical record carries its episode.** Seventeen record types that had none now have
   `episode` (migration `care_pathway 0077`): outcome scores, assessment attempts and tool
   decisions, safety plans, co-sign requests, intervention deliveries, observation (level changes,
   entries, handovers), restrictive practice, risk proposals, capacity assessments, visit consents,
   therapy courses, OAT enrolments, naloxone supplies and statutory legal forms. New rows are
   stamped on save with the client's open episode, else their latest (`episode_scope.py`); a row
   that already carries one is never changed. Existing rows were matched to the episode running
   when they were created. The v3 `mhp_program.PsychotherapySession` archive is read-only and was
   not changed.
6. **Episodes of care** (client record → Episodes of care; GET `care/clients/<id>/episodes/`): each
   episode with its dates, branch, coordinator and outcome. **Open episode record** opens the
   client report limited to that episode (`?episode=<id>` on `care/clients/<id>/report/` and
   `…/report/print/`, Preview and PDF): its triages, intake, care plan, admissions, interventions,
   group sessions, outcome scores and outcome, discharges, notes, appointments, follow-ups and
   activity. Allergies and active alerts are the client's and stay. Same access rules as each
   record's own screen; every opening is a VIEW (an EXPORT for a PDF) naming the episode.
7. **An ended episode.** When the client's latest episode has ended, the journey screens say so
   and point to its episode record; the Triage tab stays usable to start a new episode.

Reversibility: cheap. The migration adds a nullable link and fills it; reversing drops the column.
No signed record's content changes.
8. **Every client-record screen shows the current episode only** (`episode_scope.in_current_episode`:
   the open episode, else the latest; rows with no episode count as the first one's). Triage list,
   timeline, snapshot, vitals, diagnoses and encounters, prescriptions, labs, notes, psychiatry
   assessments, psychotherapy notes and courses, group entries, outcome scores and tools,
   withdrawal scores, interventions, safety plan, co-sign requests, observation, restrictive
   practice, risk proposals, capacity, visit consents, legal forms, OAT and naloxone, follow-ups,
   the needs-attention list and the banner's open-task count. A new episode's safety plan,
   psychiatric assessment and withdrawal scoring start afresh. Allergies, active alerts, clinical
   findings and the medication list follow the client.

### 2026-12-03 — stopping a medication order; dispensing that can be retried and reversed; security review

On the owner's decisions of 2026-12-03 (mapping confirmed before building, §7; "quantity optional"),
this closes the open "stopping a medication order" item from 2026-11-30.

1. **Order status** (`care_pathway/medication_orders.py`, POST `care/prescriptions/<id>/status/`).
   An order is active, on hold, stopped or entered in error (R4 `MedicationRequest.status`). Hold and
   stop need a reason from HL7's `medicationrequest-status-reason` (13 codes, read from
   `hl7.fhir.r4.core` 4.0.1, served as `medication-order-status-reason`, migration `care_pathway 0078`)
   and a note; resume needs neither. Prescribers hold, resume and stop; entered in error is the
   person who placed it or a holder of `clinical.cosign`. Licence check as for signing. Each change is
   an append-only `PrescriptionStatusChange` row (RLS, branch-scoped, mental-health record) and an
   audit entry. A pending co-sign request is withdrawn (`CosignRequest` `WITHDRAWN`).
2. **What an inactive order stops.** No MAR due slots (doses already given stay), no administration,
   no confirmation, no dispensing, not on Orders awaiting payment, not added to a bill.
3. **A dose change is a replacement.** "Change dose" places a new order that `replaces` the old one,
   which is stopped as "Replaced by a new order" (R4 `priorPrescription`). Signed orders are never edited.
4. **Quantity to dispense** is optional (`PrescriptionItem.dispense_quantity`, R4
   `dispenseRequest.quantity`). When set, the pharmacy can't dispense more than remains.
5. **Dispensing** (`pharmacy/dispensing.py`). Idempotent on `client_request_id`; every batch taken
   is a DISPENSE `StockMovement` linked to its `DispenseRecord`. A dispense recorded in error is
   reversed within **24 hours** with a reason: the stock goes back (DISPENSE_REVERSAL movement), its
   charge is voided unless invoiced, the record stays marked reversed. A **controlled drug** is
   reversed only by a second person, never the dispenser. Owner to confirm both limits.
   `DrugStockItem` (batch) is read-only through the API: stock changes only through the ledger.
6. **FHIR.** `MedicationRequest` gains statusReason, authoredOn, dispenseRequest.quantity and
   priorPrescription; stopped with nothing given or dispensed is `cancelled`; each status change is a
   `Provenance` (activity as text). Three examples (`medication-routine-national-product`,
   `medication-edge-stopped-replaced`, `medication-omission-entered-in-error`);
   `test_medication_orders.py` is in CI's conformance step; HL7's validator passes them.
   `MedicationDispense` is not emitted. Never sent to the SHR (2026-10-23).

**Security and audit review, same day:**
- HIE call log: national ID, practitioner ID, consent and authorisation tokens are redacted; client
  lookups, member verification, benefits and SHR bundles are kept only as a fingerprint (SHA-256,
  size, keys). The audit trail keeps `ShaTransactionLog` / `ShaCallbackEvent` bodies only as a hash.
- SHA status callbacks never set a state themselves: the system asks the HIE for the current state.
  A callback naming another facility's FR code is recorded, not applied.
- Throttles: HIE lookups 60/min, OTP 10/min, callbacks 300/min per client (env-overridable).
- Client SHA interventions and contacts are finance-only; lab orders, specimens and results are read
  only by lab or clinical staff; a lab order's client and test are fixed; cost-centre revenue is
  finance-only; a store's branch can't be changed, and only to a branch the user can open.
- Newly audited reads: the billing workspace, the billing CSV (EXPORT), Orders awaiting payment, the
  SHR visit list and the SHR preview; dispense reads; `remember_line` changes.

Open for the owner: whether clinicians should read a client's billing tab (audited, not restricted);
role checks on pharmacy reads; requiring `client_request_id` on every dispense; what to do with
HIE log and audit rows written before today that hold ID numbers (append-only, not scrubbed).

Reversibility: cheap. Additive (`clinical_encounter 0014`, `care_pathway 0078`, `pharmacy 0009`).
No signed prescription changes; orders placed earlier are active with no quantity.

### 2026-12-03 — clients seen only at their branches; each module only with its permission

On the owner's decisions of 2026-12-03 ("clinicians should only see the clients in their branches;
a pharmacist must only see pharmacy; everything else only if they have that permission"; a new
registration permission, enforced on the server and in the menus):

1. **Clients belong to branches** (`tenancy/branch_scope.patient_scope_q`). A branch sees a client
   who was registered there (`Patient.registration_branch`, stamped with the working branch), who
   was brought in there (`PatientBranchLink`), or who has an episode of care there. This replaces
   the organisation-wide registry of 2026-10-26. A client registered before branches were recorded,
   with no branched episode or link, stays visible across the organisation. Identifiers, contacts,
   allergies, consents and the care team follow the client.
2. **Client-level records keep their branch.** Safety plans, outcome scores, findings,
   observations, consents, OAT, naloxone, co-sign requests, attachments and the other records with
   no encounter now carry the branch they were written at, plus their episode (`care_pathway 0077`),
   and are seen there. Active risk alerts and allergies follow the client, so a risk is never
   hidden from the clinician in front of them. Another branch sees an alert's title, status and
   dates, but not who raised or resolved it. Migration `client_registry 0032` backfills the
   registration branch from the client's first episode, encounter or appointment (or the only
   branch). It backfills each record's branch from its own episode, else the episode running when
   it was written, else the registration branch.
3. **Another branch's client.** Registration's duplicate check shows a probable match (name, date
   of birth, phone) only when the clerk can already see that client. An exact identifier match at
   another branch says where the client is registered and nothing about them. **Bring into this
   branch** (POST `care/registrations/bring-to-branch/`) takes that identifier and a required
   reason. It writes an append-only `PatientBranchLink` (identifier kind only, never the number)
   and a `PATIENT_BRANCH_LINKED` audit entry. The client is never registered twice. Identity
   administration, not clinical content: no FHIR resource.
4. **Module permissions** (`apps/accounts/module_access.py`, a default DRF permission class).
   Each API route group opens only to holders of its permissions (any one is enough):
   - registry and registration: the new `records.registration` (`accounts 0031`). It was given to
     Front Desk, Records Officer and every role that records clinical care, merges records or
     prepares administrative documents, so nobody who used the registry loses it;
   - the client record and clinical modules: `clinical.care.record`;
   - laboratory: clinical staff or `laboratory.*`;
   - pharmacy: clinical staff or `pharmacy.dispense`. A Pharmacist reads the orders it dispenses
     against (`care/clients/<id>/prescribing/`, read only) and the client's banner;
   - billing and claims: `finance.manage` (clinicians keep read access, as before);
   - the admitting officer: the legal routes and decisions;
   - finding a client by name or number: anyone whose work starts from a client.

   Org Admin keeps the access it had. Routes no module owns (sign-in, my profile, notifications,
   My Tasks, value sets, platform and governance) keep their own checks. A refused request gets
   "You don't have access to this part of the system. Ask your Org Admin."
5. **Menus follow.** Every clinical menu item names its permission. A Pharmacist sees Pharmacy &
   medication only and lands there. Front Desk sees the Client Registry and Documents. Someone
   with none is told to ask their Org Admin. The header client search is shown only to those who
   may open the record.

**Fixed, same day.** The discharge summary's FHIR bundle failed after the 2026-12-03 medication-order
change: a discharge medication line has no order, and the MedicationRequest builder read one.

Behaviour change: anyone whose role holds none of a module's permissions loses that module. An Org
Admin restores it by giving the role the permission. Not clinical data capture; no FHIR change.
Reversibility: cheap. Additive columns and a link table (`client_registry 0031–0032`,
`care_pathway 0079`, `documents 0007`, `mhp_program 0012`, `accounts 0031`). No record changes;
removing the permission class restores the old access.

### 2026-12-03 — clinical reads closed to non-clinical staff (audit finding 1)

From the owner's audit report (Critical: "API permissions"), confirmed ("yes go ahead"). Several
reads and writes still only checked that someone was signed in, so a front-desk account could open
clinical content through the API even though no screen showed it. They now need clinical staff
(`clinical_only()`, `clinical.care.record`):

- the triage encounter (GET `care/triage/<id>/`), the psychiatry queue;
- the intake, its draft (read and save) and its signed summaries;
- the client's allergies and medication history;
- the care-plan workspace, deciding a care-plan action, and updating a plan task.

Opening the psychiatry queue now writes one VIEW audit entry per client listed; it returns names and
priorities, and before this it was not audited. Front desk keeps registration, registry search and
starting an episode (2026-12-03), none of which use these endpoints.
`test_clinical_permissions.py` pins the refusals.

Not clinical data capture; no FHIR change. Reversibility: cheap — access checks only, no record changes.

### 2026-12-04 — Kenya MOH reporting: MOH 204A/B, 705A/B and 240

On the owner's decision of 2026-12-04 ("go with your recommendation for phase 1 and all"), after a
review of a multi-tenant MOH reporting guide the owner supplied. That guide is not an MOH
publication; its form codes and cadences are treated as unverified (§6). `apps/moh_reporting/`.

1. **Facility details.** Branch gains `admin_ward` (the administrative ward, not a hospital ward)
   and `khis_org_unit_uid` (11 characters, a letter then letters or digits, as DHIS2 issues them),
   set by the Org Admin in Branches & Departments (`tenancy 0030`). MFL code, county, sub-county and
   level were already there. The MOH pages list whatever is still missing, and every MOH form prints
   them.
2. **An outpatient visit** (`visits.py`) is one client, one branch, one facility day with at least
   one encounter that is not an inpatient stay, not entered in error, and not opened while the
   client was admitted. Ward rounds never count; the triage that led to an admission does. Age is
   exact on the visit day from the date of birth, or the estimated age, marked as estimated. Under 5
   → A, 5 and over → B, with no age → listed on its own and in neither form.
3. **New or revisit is recorded, never inferred.** The health records officer marks each visit on
   the MOH 204 register (`Encounter.moh_attendance` on the visit's first encounter,
   `clinical_encounter 0015`), with the client's previous visit here shown as a hint. R4: a second
   local `Encounter.type` coding, not emitted. VERIFY with the county HRIO how MOH defines "new"
   (first ever, first this year, or first for this condition).
4. **Registers (MOH 204A/B, MOH 240)** are read-time views. They name clients, so they open on screen
   and as Preview / PDF for sign-off only, with no spreadsheet. Each opening is a VIEW audit entry,
   and each PDF an EXPORT. MOH 240 shows only validated results that are still in force, plus
   rejected samples and turnaround (collection → validation).
5. **MOH 705A / 705B** are stored snapshots (`MohSummaryReport`, `moh_reporting 0001`, RLS,
   branch-scoped). They go Draft → Validated → Submitted, with the day the figures were entered into
   KHIS recorded. They are never edited. Compiling the same branch, form and month again supersedes
   the current report, and replacing a submitted one is an amendment with a required reason. The
   guide's "lock backdated clinical edits" was **not** adopted (§1): a correction is never blocked.
   A report whose figures no longer match the records shows "differs from the records".
   - Counts are **exact**, with no small-number suppression: they go to the Ministry, and withheld
     tallies can't be added into county totals. Counts only, no names or free text. A code under
     review is counted but not named.
   - MOH's 705 tally lines and their ICD mapping have not been supplied, so diagnoses are tallied by
     WHO ICD-11 code (`DEFINITION` `moh705-icd11-2026-12-04`), and every output says so. Replacing
     them with MOH's lines is a new definition. Stored reports keep theirs.
   - Preview / PDF / Excel / CSV, each audited.
6. **Who.** The new permission `reports.moh.compile` is given to Records Officer (`accounts 0032`);
   the Org Admin always has it. The server gates `moh/` (`module_access`), and the menu shows
   Reports & analytics → MOH reports.
7. **FHIR.** A summary `MeasureReport` read from the snapshot (the NACADA mapping, local
   `urn:citramac:measure:moh-705` and code systems, no masked counts) plus a `Provenance`. Examples
   in `moh_reporting/fhir_examples/` (routine month, an amendment with a code under review, a month
   with no visits); the `FhirR4ConformanceMoh*` tests are in CI's conformance step and HL7's
   validator runs on the examples.

**Not built, by the recommendation the owner accepted:**
- MOH 361A/B and 362: there is no HIV testing or care module.
- MOH 209: there is no imaging module (removed 2026-11-06).
- MOH 363 and 365: triage records the GBV incident time and the PEP / emergency-contraception
  decision, but there is no post-rape care form or SGBV register.
- MOH 502 / 503 / 505: there is no list of notifiable conditions in ICD-11.
- A KHIS DataValueSet export: there are no dataElement or categoryOptionCombo UIDs.
- Reporting-window reminders: the 5th–15th window in the guide is unverified.

Each needs either a clinical module the facility may not run or a code list from MOH / KHIS.

VERIFY with the county HRIO, before go-live: the current MOH 204, 705 and 240 templates and
their columns; MOH's ICD-11 → 705 line mapping; the "new attendance" definition; whether these
facilities report MOH 503 and/or 505 at all; the KHIS org unit UIDs.

Reversibility: cheap. The change is additive. No signed record changes; reports are snapshots,
and corrections are never blocked.

### 2026-12-04 — Supervisor: a supervision-only standard role

On the owner's decision of 2026-12-04 (asked to add a supervisor role that can open supervision
requests; chose supervision-only over a second full clinical supervisor):

1. **Supervisor is a standard role again**, copied into every organisation (`accounts 0033`). It
   holds exactly *Manage supervision requests* and *Receive risk alerts*. It opens the supervision
   queue (client name and topic), takes, schedules and completes requests, and does not open
   client records; Clinical Supervisor does. An organisation that already had a Supervisor role
   (a legacy copy someone holds, or a custom role of that name) keeps it with its permissions, so
   nobody loses access.
2. **Fixed:** the 2026-12-03 module gate refused `mhp/supervision-requests/` to anyone without
   `clinical.care.record`, although the view lets `clinical.supervision.manage` holders in. The gate
   and the "Supervision requests" menu item now accept either. Linked psychotherapy notes stay
   readable only under `psychotherapy.can_read`.

Not clinical data capture; no FHIR change. Reversibility: cheap. Reversing removes only the new
copies nobody holds.

### 2026-12-04 — allergy criticality captured

This closes the 2026-11-30 open item "Kenya Core's AllergyIntolerance profile also needs
`criticality`, which is not captured".

1. **Captured by the clinician.** `AllergyRecord.criticality` (`client_registry 0033`) holds a code of
   HL7's `allergy-intolerance-criticality` (low / high / unable-to-assess, read from
   `hl7.fhir.r4.core` 4.0.1). It is served as `allergy-criticality` (`care_pathway 0080`) and chosen
   on the intake allergy record. A new record needs one. It can be changed but never cleared.
2. **Never inferred.** It is not derived from severity. Client-reported allergies (registration,
   triage) and earlier rows stay blank, shown as "Not set — choose", until a clinician sets it.
3. **FHIR.** The record-copy `AllergyIntolerance` carries `criticality` when set and omits it
   otherwise. It is still emitted as base R4, not against Kenya Core's AllergyIntolerance profile,
   because that profile also needs `category` (not captured), a coded substance, and a `type` (ADR
   has none), and it binds `clinicalStatus` to a condition code system. The allergy examples carry
   criticality, and CI's conformance step checks them. Not sent to the SHR (2026-10-23).

Reversibility: cheap. One added field. No signed record changes.

### 2026-12-04 — reminders by email and SMS

On the owner's instruction ("all reminders … through emails and sms"), every scheduled reminder now
goes in-app, by email and by SMS, through the `NotificationDelivery` outbox, so each send's outcome
is recorded. A person with no email or no phone on file gets the channels they have.

1. **Already both:** subscription reminders and grace/expiry notices, branch facility-licence
   renewals, records-retention notices, and client appointment messages.
2. **Added:**
   - Practitioner expiry reminders (practising licence, NACADA accreditation, indemnity cover): SMS
     for the person, who had email only, and email + SMS for the reviewers, who had in-app only.
   - Breach-notification deadline reminders: email + SMS for Org Admins and Super Admins (they were
     in-app only). The text carries the incident reference, the track and the deadline, never what
     the breach involved.
   - Super Admins' daily subscriptions digest: SMS only on a day something needs action (a tenant in
     grace or expired, or an undelivered notice). The email is unchanged.
3. **Unchanged, by the rules above:**
   - **Appointment messages** still go only on the channels the client said YES to (`APPOINTMENT_SMS`,
     `APPOINTMENT_EMAIL`, 2026-11-05), and SMS only where the branch has SMS reminders on. A client
     who agreed to both gets both. Sending without consent would tell whoever reads the phone or
     mailbox that the person attends a mental-health facility.
   - Notices that name a client or clinical work stay in-app only (task assignment, lab results,
     care-plan assignment, download requests; 2026-12-01). Care-plan review due stays in My Tasks
     (2026-11-27). Sign-in nudges (profile incomplete, setup checklist) stay in-app.

Not clinical data; no FHIR change. Reversibility: cheap. Messages already sent can't be recalled.

### 2026-12-07 — intake Section 1: "why now" is part of the client's own description

On the owner's decision of 2026-12-07, Section 1 asks one question where it asked two:
*Client's own description — "What brings you here, what has changed recently, and what made you
seek help now?"* (the existing required `pres.own`). The separate question "What has changed
recently? What made the client seek care now?" (`why_now`) is no longer asked. Intake field
labels are shown in sentence case, not capitals.

1. **New intakes** no longer ask `why_now`. The field stays in `intake_schema` marked `retired`,
   so it is never served to the form but signed intakes still show their answer in the summary,
   versions and client report.
2. **Editable intakes** that already hold a `why_now` answer (a draft, or the next version cloned
   from a signed one) have it moved under the description, headed "Recent changes", when
   they open or are saved (`intake.fold_why_now`). Nothing typed is lost; signed versions are never
   changed.
3. **From triage.** The description is pre-filled from the signed triage's main concern (`c_concern`)
   followed by its brief description (`c_description`), which is where triage records what has
   happened. The triage form itself is unchanged.
4. **Concern from another source** is asked first: *"Is there a concern from a referrer, family or
   another source?"* (`pres.referral_concern`, served `yes-no`). The concern itself (`pres.referral`)
   is shown and kept only after Yes; No removes it (X-08). An editable intake that already holds
   concern text is answered Yes when it opens or is saved (`intake.mark_referral_concern`), so
   nothing written is lost. Signed intakes are unchanged.
5. **Every "Other" has a place to describe it.** Choosing Other opens *"Describe the other …"*
   (`<field>_other`), kept only while Other is chosen: type of presentation, current symptoms,
   sleep problems, medical conditions, employment status, living situation, strengths and
   barriers to care. (Forensic history already has its detail box.) A `show_when` rule may now depend on a
   multi-choice answer (any ticked code), on the form and on the server (`intake_schema.shown`).
6. **Labels.** "Onset / duration" is now "Duration of presenting problem", a text box like the
   others (same key, so earlier answers are unchanged). Each question in a schema section is its
   own row; an answer of three options or fewer is shown as radio buttons; a follow-up question is
   indented under the one that opens it.
7. **Describe current symptoms, severity, frequency, triggers and impact.** Under the
   current-symptoms list, each ticked symptom has its own compact row
   (the symptom's name and a box: severity, frequency, triggers and impact), stored as
   `sx.symptom_notes` keyed by the symptom code (field type `keyed_notes`). A note is kept only
   while its symptom is ticked (`intake_schema.prune_keyed_notes`, X-08). The overall
   free-text box (`sx.hpi`) is now "Additional notes on current symptoms". Summaries name each note by its symptom.
8. **"Additional notes on current symptoms" is no longer asked** (`sx.hpi` marked `retired`). An
   editable intake that still holds text there has it moved under the client's own description,
   headed "Notes on current symptoms" (`intake.fold_hpi`). Signed intakes keep and show it.
9. **Tools recommended from symptoms** (`tools.py`, owner's decision): "Racing thoughts" now also
   recommends GAD-7 (it already recommended MDQ), and "Mood swings" recommends MDQ. A recommendation
   only; the clinician decides. Signed intakes and recorded tool decisions are unchanged.
10. **Sleep problems: None** is an option (first, `care_pathway 0081`). On any multi-choice
    answer, None stands alone: ticking it clears the others and ticking another clears it.
11. **Sleep in one place.** Hours of sleep, sleep quality and sleep problems are one group headed
    "Sleep", first after the symptom notes (then "Appetite, energy and functioning"), each a panel with a plain heading whose short questions sit in aligned columns, three on a wide screen (text boxes and follow-ups take a full row). Hours of sleep must be
    0–20 in half hours; the form shows the limit and never saves a value outside it, and the server
    refuses one (`intake._validate_numbers`). Insomnia and Hypersomnia can't be recorded together
    (`exclusive`), nor None with anything; Nightmares and Other combine with either.

FHIR: unchanged (QuestionnaireResponse; the field had no code). Reversibility: cheap — a form
change; restoring the field means removing `retired`.

### 2026-12-07 — audit fixes: confidentiality, medicines, signing races, sign-in, money

From an audit report the owner supplied. Each item is a fix of existing behaviour; nothing new is
captured except where named.

1. **Psychotherapy notes.** The therapy overview (`care/clients/<id>/therapy/`) and the previous-note
   panel return a session's text only under `psychotherapy.can_read` (a session with no structured
   note: its therapist or full MHP access, as the client report). Otherwise "withheld".
2. **Medicines.** A telephone / PRN order is neither given (either MAR route) nor dispensed until
   confirmed, so a declined one never is. The legacy `ipd/mar/` route takes the PRN and
   controlled-drug flags from the order and refuses another admission's order. A dose time stays
   chartable for 24 h, so a 22:00 dose not charted by midnight shows as missed. An allergy recorded
   after the order was placed is flagged on the MAR and at dispensing and needs a written reason
   (`MedicationAdministration` / `DispenseRecord.allergy_override_reason`, `ipd_ward 0015`,
   `pharmacy 0010`). The PRN maximum counts doses given under the order a dose change replaced.
   Placing an order is idempotent on `client_request_id` (`clinical_encounter 0016`).
3. **Signing races.** Signing and autosaving a triage, an intake and a progress note lock the row
   first, so an autosave never turns a signed record back into a draft and a double click signs once.
4. **The audit trail** keeps psychotherapy note sections, session notes, progress-note text, intake
   narrative and care-plan free text only as a hash (`MODEL_CONTENT_FIELDS`). Rows written before
   today are append-only and keep what they hold.
5. **Sign-in.** Rate limits count atomically; wrong one-time codes are capped at 10 a day per
   account across codes. A refresh or access token issued before the last password change is
   refused, and every rotated refresh token is recorded (so logout and the session cap reach it).
   Production refuses to start with the committed `SECRET_KEY`. SMTP has a 20 s timeout
   (`EMAIL_TIMEOUT`) and Celery tasks a 30-minute hard limit.
6. **SHR.** "Send" claims the outbox row as the drain does, so a bundle is never sent twice at once.
7. **Money.** An order already on the bill is not charged again at hand-over. A charge on an invoice
   or on a claim the payer has not rejected is never voided by a discharge, reversal, cancellation or
   intervention void (`ChargeItem.billed_as`); finance corrects it. Payments and claims lock the
   client first. An SHA callback whose re-read fails is retried, and set aside after 12 tries
   (`ShaCallbackEvent.attempts`, `dha_interop 0012`).
8. **Access.** Release authorizations are read only by those who may record them. A signed statutory
   copy can't be archived or renamed through the generic attachment edit.
9. **Removed** (no caller): `apps/triage` views/serializers/tests, `OutpatientsView`,
   `notify_supervisors_of_risk` and its template, `factory-boy`, `django-storages`, and unused
   frontend modules and API wrappers.

FHIR: unchanged. Reversibility: cheap. Additive fields; no signed record changes.

### 2026-12-07 (cont.) — audit fixes, second pass: races, money, reports, messages, access

From the same audit report. Each item is a fix of existing behaviour. No migration and no new field.

1. **Races.** The row is locked first for each of these: signing a care plan (two signers would get
   the same version), completing a care-plan action, amending a statutory form, a co-sign request,
   starting a psychiatric review, a triage re-check (a double click records one), a shift handover,
   compiling an MOH 705 (the branch is locked, so a first compile of a month happens once) and
   editing a lab result (an edit can't undo a validation). Signing a psychiatric assessment sends the
   draft's id. A second click on a draft that is already signed is refused instead of signing an
   empty note.
2. **Sign-in.**
   - A failed attempt is counted before the password is checked, so guesses sent together can't all
     pass.
   - Of two refreshes sent with the same token, only the first gets a new token.
   - A one-time code or setup token can't be renewed once it is used. It can't renew a withdrawn
     invite, and it can't renew a deactivated account. Only an open invite activates an account.
3. **Branch access.** With no working branch chosen, only organisation-wide roles count; a role held
   at one branch no longer opens another branch's records.
4. **Money.**
   - An order on the bill covers the quantity billed. Units dispensed beyond it are charged at that
     bill line's service. Before this, every repeat dispense was free.
   - In the billing overview, insurer remittances pay the claimed share first and the client's own
     payments the unbilled share first. A client payment is limited to what the client owes. A
     remittance is limited to what its claim still owes.
5. **Reports.** The NACADA NDO report and the Clinical Report cover whole calendar months only.
   Without this, two overlapping periods could reveal a withheld "<5" count by subtraction. Their
   pages ask for From / To month.
6. **Messages.**
   - When the SMS gateway gives no answer in time, the SMS is marked failed and is never resent. It
     may already have arrived, and a repeat would tell whoever reads the phone again.
   - A delivery is not attempted before its backoff time.
   - The retry sweep now queues deliveries instead of sending them one after another.
7. **Ended episodes.** A care plan whose episode has ended can't be changed through the plan or
   action endpoints, and an action in a signed plan is changed only through the next version.
   Psychiatry and withdrawal deliveries complete actions in open episodes only.
8. **Access.**
   - Data-subject requests and erasure requests are open to the Org Admin, the compliance officer,
     the Auditor (subject requests only), and holders of `records.registration` or
     `clinical.care.record`. Before this, any signed-in account had access.
   - Django admin now also hides the SHR cache, the HIE call log, the v3 offline archive,
     notifications and their deliveries.
9. **Dates.** Triage text and the NACADA "not in the future" check use the facility's time zone.
   Frontend "today" and month ranges use local time, not UTC (`frontend/src/lib/dates.ts`).
10. **Removed** (no caller): unused helpers in care_pathway, the SHR and SHA modules, retention and
    notifications, and unused frontend API wrappers. `react-router-dom` is a runtime dependency.

FHIR: unchanged. Reversibility: cheap. No record changes. Signed records and issued charges are untouched.

### 2026-12-07 — intake risk follow-ups become assigned Tasks

On the owner's approved follow-up mapping and named-assignee rule: the four non-emergency
follow-ups selected in a signed intake become shared `CareTask` records, each assigned to one
eligible clinician at the episode's branch. Safety plan maps to `safety_plan`; enhanced
observation maps to a review task only and does not place an observation order; urgent psychiatric
review maps to `urgent_psychiatric_review`; safeguarding maps to `safeguarding_intervention`.
Every task links to the episode's existing CarePlan action where one exists and notifies its named
assignee in-app without exposing the action in the preview.

Emergency / medical escalation remains immediate: the clinician acts and records what was done in
"Immediate actions already taken"; selecting it does not queue delayed work. "Structured risk
formulation completed" is not a follow-up action; the existing signature field records it. When a
signed intake is amended, prior task selections remain on the signed version and are cleared from
the new draft so signing it cannot raise duplicate work.

FHIR R4: each task is a `Task` under the published Kenya Core 1.0.0 `kenya-core-task` profile,
using the existing HL7 `task-code` `fulfill` and the existing local `triage-action` coding. The Task
references the intake's Encounter, which hangs off its EpisodeOfCare; its `Provenance` is returned
with it in a read-time collection Bundle. The read is audited. Three Task examples and base R4 /
Kenya Core profile conformance tests are in the CI FHIR gate. These tasks are facility-internal,
not sent to the SHR.

Reversibility: additive, with a uniqueness guard per signed intake and action. Signed intakes are
never changed; tasks retain their lifecycle and link to the shared plan. Emergency escalation is
not deferred by this workflow.

### 2026-12-08 — suspected allergy, reviewed by a named clinician

On the owner's decisions of 2026-12-08 (mapping stated before building, §7; "warn only"): the allergy
record (intake Section 5, and a new Allergies page) has a fourth status, **Suspected allergy**, for a
reaction the client can't confirm (e.g. "a rash after an injection last year").

1. **Recording it** opens a short form: substance, reaction if known, criticality, the clinician who
   will review it (clinical staff at the client's branch) and an optional note. It is stored as an
   `AllergyRecord` with `verification_status` UNCONFIRMED and its own flag `suspected`, which is what tells
   it apart from a client-reported allergy. The client's status is `SUSPECTED` while only suspected
   allergies are live (`client_registry 0034`). The status can't be set to Suspected without a record.
2. **The review** is a `CareTask` (action `allergy_review`, served in `triage-action`, migration
   `care_pathway 0083`), focused on the record, assigned to the named clinician and notified in-app
   with the client and module only. It opens the client's Allergies page
   (`/clinical/clients/<id>/allergies`). It is completed by confirming, refuting or resolving the
   allergy there, never by a bare status change. Where the review leads (a specialist referral, say)
   goes through the existing referral paths. "Confirm — unchanged" no longer confirms a suspected
   allergy, and an open suspected allergy does not hold up signing the intake.
3. **Prescribing** a medicine that matches a suspected allergy warns ("Suspected allergy to …, not
   confirmed, review pending"); it never blocks. Once confirmed, it blocks like any allergy.
   **Unchanged:** a client-reported allergy of type "allergy" still blocks a matching medicine, as it
   did before. Changing that is a separate decision.
4. **Banner:** "Allergy suspected" in orange, each item marked "(suspected)".
5. **Only the assigned clinician acts on it**, on the Allergies page: **Confirm** (it becomes a known
   allergy and blocks), **Rule out** (refuted; the status is asked again if nothing else is live) or
   **Refer** when they aren't sure. Anyone else, and the intake itself, sees "Under review · <name>"
   with the row read-only; the server refuses their confirm, rule-out, edit or refer (403).
   **Refer** marks the review in progress with outcome `referred` (the allergy stays suspected and
   keeps warning) and opens the catalogue's Clinical / specialist referral letter (`DOC-REF-01`)
   for the client, where the destination and reason are written. When the result is back, the same
   clinician confirms or rules it out, which completes the review.

FHIR R4: `AllergyIntolerance.verificationStatus` `unconfirmed` (HL7 allergyintolerance-verification,
read from hl7.fhir.r4.core 4.0.1, already mapped in the record copy), clinicalStatus `active`, on the
Patient. The review is a `Task` (code: the local `triage-action` `allergy_review`), focus the
AllergyIntolerance, not emitted yet. Never sent to the SHR (2026-10-23). Reversibility: cheap.
Additive; no signed record changes.

### 2026-12-09 — DHA gap register: audit trail controls; the first attempt reverted

On the owner's instruction (DHA Gap Register & Remediation Plan v1.1, 8 December 2026; "leave
alone backup"; "revert, fix and continue"). Status per gap: `docs/security/DHA_GAP_TRACKER.md`.

1. **Reverted.** Commits `ad637f2`, `95fd421` and `0c259be` were reverted (`2e5c204`) before any
   deploy. CI was red, so neither server received them. Sign-in could not issue a token outside
   production. Production would not start without ES256 keys no overlay provides.
   `client_registry 0036` blanked `Patient.national_id` / `passport_number`, which registration,
   the MHA forms, the subject-access export and the client report still read, while the
   plaintext stayed in `PatientIdentifier`. Every audit outcome was PENDING, TOTP was never
   checked at sign-in, and the idle timeout was extended by every background refresh.
2. **Personal data in the trail (G21).** A client's and an emergency contact's ID numbers,
   passport, phone, email and address, and `PatientIdentifier.value`, are kept only as a
   fingerprint (`signals.MODEL_PII_FIELDS`). Every fingerprint is now a keyed HMAC-SHA256
   (key derived from `SECRET_KEY`): a plain hash of an 8-digit ID is reversed by trying them all.
   Rows written earlier keep what they hold.
3. **Security events (G24–G26).** `ACCOUNT_LOCKED` (password limit first reached, then each
   refusal while locked; the daily wrong-code cap), `MFA_FAILED` (wrong or expired code, never
   the code) and `ACCESS_DENIED` (every 403: route and method only; a 401 is not logged, because
   an expired access token is refused every 15 minutes in normal use).
4. **Many-to-many changes (G27)** — roles, branches, role permissions and the other auto-created
   many-to-many tables — log ADD / REMOVE / CLEAR with the ids.
5. **Audit metadata (G28).** `session_id` (a `sid` claim minted at sign-in and kept across
   rotation; never a token), `outcome` (SUCCESS / FAILURE / DENIED; earlier rows blank),
   `environment` (`ENVIRONMENT_NAME`, set per overlay) and `service` (api / background). Sign-in
   events now carry the request id (it was always empty). Migration `sysadmin_audit 0012`.
6. **Tamper evidence (G22).** `AuditSeal` (`sysadmin_audit 0013`, append-only, trigger):
   every 15 minutes the rows of the period since the last seal, up to one hour ago, are hashed
   in order and sealed with HMAC-SHA256 over the previous seal. Each seal hash is also logged.
   A daily check recomputes every seal and alerts platform admins in-app, by email and SMS.
   The key is outside the database (`AUDIT_SEAL_KEY`, else derived from `SECRET_KEY`; old keys in
   `AUDIT_SEAL_PREVIOUS_KEYS`). Nothing locks the write path. Limit: whoever holds both the
   database and the key can re-seal; the logged hashes catch that once logs leave the server.
   Symmetric primitives keep 128-bit strength against a quantum adversary.
7. **Redis pinned (G43)** to `7.4.12` by digest. VERIFY: Redis 7.4's support window, and whether
   to move to Redis 8 or Valkey.

Open for the owner (detail in the tracker): G10 national-ID encryption design (§3 item 7); G12
ES256 is not post-quantum and HS256 with a 256-bit key is, so ask DHA to accept HS256; G15 hybrid
post-quantum TLS key exchange needs OpenSSL ≥ 3.5 on the servers; G17 TOTP policy; G18 idle
timeout needs the frontend to refresh only on activity; G23 the migration credential is in the
Secret every backend pod loads.

Not clinical data capture; no FHIR change. Reversibility: cheap. Additive columns and a table;
no record changes.

### 2026-12-09 (cont.) — MOH reports in the Org Admin console; cookie notice; support access read-only by default

On the owner's instructions the same day:

1. **MOH reports** are also in the Org Admin console (Reports → MOH Reports,
   `/org-admin/reports/moh`, the same page as the clinical workspace's). An Org Admin already held
   `reports.moh.compile` but had no way to the page. The MOH 705 tab opens on the chosen month:
   the four steps (mark MOH 204 → compile → validate → enter into KHIS), and each form's status
   with its next action. Compiling a submitted month again waits for the amendment reason. The
   MOH 204 register shows how many visits are marked. Presentation only; no FHIR or record change.
2. **Cookie notice** is one short card ("Essential cookies only", a link to the cookie policy,
   "Got it"). It stays a notice, not a consent prompt: everything CITRAMAC keeps in the browser is
   essential or an interface choice. Adding any non-essential cookie needs a real opt-in first.
3. **Support access** (`compliance.SupportAccessGrant`):
   - A grant is **read-only** unless the request asked to make changes
     (`allow_changes`, `compliance 0004`) and the facility approved it seeing that. A write under
     a read-only grant is refused (403, and an ACCESS_DENIED entry). Grants approved before today
     are read-only.
   - The requester is told in-app when the facility approves, declines or revokes.
   - Each request made under a grant is audited with its access level, session, request id,
     environment and service.

   Not built: a screen for platform staff to work under a grant (today each API request must carry
   the `X-Support-Grant` header by hand).

Reversibility: cheap. One added field; no record changes.

### 2026-12-09 (cont.) — encryption at rest on the VPS servers (G09)

On the owner's decisions of 2026-12-09 (a passphrase at reboot; database dumps move onto the
encrypted volume; demo first, live after a day; the OS upgrade for post-quantum TLS is a separate job):
everything CITRAMAC keeps on a server's disk is in one LUKS2 container (AES-256-XTS, Argon2id),
`infra/vps/vault/`. That covers k3s state (Postgres, Redis, Kubernetes Secrets), pod volumes and logs,
uploaded files, and every database dump. Its passphrase is not on the server: after a reboot the site
stays down until `citramac-vault open` is run, and k3s and auto-deploy cannot start while it is
locked. Losing the passphrase loses that server's data. Demo was done on 2026-12-09. Live is not done
yet. Not covered: field encryption of identifiers (G10) and the other services that share the demo
server. Not clinical data capture; no FHIR change. Reversibility: cheap until `purge-plain`; afterwards
the data exists only inside the container.

### 2026-12-09 (cont.) — medication courses end; depot injections scheduled and recorded in clinic

On the owner's decisions of 2026-12-09 (mapping stated before building, §7):

1. **Course length.** An order may carry a course length in days (1–365; blank runs until it is
   stopped, as before). It ends exactly that long after it was placed (`PrescriptionItem.ends_at`).
   From then on no dose time is offered on the MAR, and it can't be given, dispensed, held or
   resumed. Every 15 minutes (`complete-finished-courses`) it becomes **Course complete**
   (R4 `MedicationRequest.status` `completed`), with a status change by the system (reason text
   "Course complete"; its Provenance names the prescriber who set the length). A stat dose takes no
   course length. R4: `Dosage.timing.repeat.boundsDuration` (UCUM `d`).
2. **Depot (long-acting) injections.** New frequencies: weekly, every 2, 3, 4 and 12 weeks. A depot
   order needs the date its first dose is due (90 days back to a year ahead). Each later dose is due
   one interval after the last dose given under that order. "Change dose" carries the next due
   date into the new order for the prescriber to confirm. On the ward MAR the due dose stays
   open, however overdue, until it is recorded. R4: `timing.repeat` frequency 1 per `period` days,
   with `boundsPeriod.start` set to the first due date.
3. **Depot injections due** (Pharmacy & medication, `/clinical/pharmacy/depots`, GET `care/depots/`):
   depots due within 7 days or overdue at the user's branches, for clinical staff. Each client listed
   is a VIEW audit entry. A client who is not admitted has the dose recorded there: given, declined or
   withheld, with the MAR's checks (active and confirmed order, a reason for an allergy recorded
   since the order, a witness for a controlled drug, a reason when declined or withheld). A second
   "given" within 24 hours is refused. An admitted client's depot is charted on the ward MAR.
4. **A dose given in clinic** is a `MedicationAdministration` with no admission. It carries the
   client and today's clinic encounter (R4 `MedicationAdministration.context`, in its
   EpisodeOfCare), and it is branch-scoped through that encounter. Every MAR row now carries its
   patient (`ipd_ward 0016` backfills it from the admission), which the record copy and retention use.

VERIFY: the facility's depot clinic time (`DEPOT_DOSE_TIME`, 08:00, like the drug rounds).
Examples: `medication-depot-every-4-weeks.json`, `medication-edge-course-completed.json` (in CI's
conformance step with the other medication examples). Not sent to the SHR (2026-10-23).

Reversibility: cheap. Additive fields (`clinical_encounter 0017`, `ipd_ward 0016`). Orders placed
earlier keep their text duration and have no end. No signed order or recorded dose changes.

### 2026-12-09 (cont.) — pharmacy minimum levels, low stock and expiry alerts

On the owner's selection of 2026-12-09 ("stock alerts"). `apps/pharmacy/stock_alerts.py`.

1. **Minimum level** per medicine per store (`StockLevel`, `pharmacy 0011`, RLS, branch-scoped
   through the store), set on Stock & receiving → Minimum levels by `pharmacy.dispense` holders or
   an Org Admin (GET / POST `pharmacy/stores/<id>/levels/`). A medicine whose **in-date** stock is
   at or below it is low; expired batches don't count, because they can't be dispensed. Changed in
   place: configuration, every change in the audit trail.
2. **Daily alert** (06:15, `pharmacy-stock-alerts`). Each store with a low medicine, an expired
   batch still on hand, or a batch expiring within 90 days sends one alert, in-app, by email and by
   SMS (2026-12-04), to its branch's `pharmacy.dispense` holders and the Org Admins. It names
   medicines and counts only, never a client. The same list is sent once; it goes again only when
   what is on it changes. Critical when a medicine is at zero or an expired batch is on hand.
3. **Blind count kept.** While a stock-take is open, the levels card hides on-hand figures and the
   low list, and no alert is sent until the stock-take closes.

Inventory, not patient data: no FHIR resource, no `EpisodeOfCare` hook. Reversibility: cheap —
additive; no record changes.

### 2026-12-09 (cont.) — controlled medicines: the facility's list, a second person on stock, a register

On the owner's decisions of 2026-12-09 (pharmacist marks per medicine; second-person check on stock;
Org Admin sign-off on stock-take corrections; a running register). `apps/pharmacy/controlled.py`,
Pharmacy & medication → Controlled medicines (also in the Org Admin console).

1. **Marked per medicine** (`ControlledMedicine`, `pharmacy 0012`, RLS) by `pharmacy.dispense`
   holders or an Org Admin, with an optional note. A mark is removed with a reason, never deleted.
   Kenya Core 1.0.0 carries no controlled-drug schedule, so this is the facility's own list.
   **VERIFY** each medicine against the national controlled-drug schedule; no Act or schedule is
   cited. Every order for a marked medicine is a controlled-drug order: the prescriber's tick is
   set and locked (`interventions.place_order`), so the MAR witness (2026-11-30) and the
   two-person dispense reversal (2026-12-03) follow from it. Orders placed earlier keep their flag.
2. **Second-person check.** A delivery, adjustment, return or transfer with a marked medicine on it
   is held (`ControlledStockCheck`, 202) and no stock moves. Another member of pharmacy staff,
   never the person who asked, confirms it. That runs the same service with the same payload as the
   person who asked, so every usual check (stock on hand, expiry, batch) is made again then.
   Otherwise they decline it with a reason. A retry with the same `client_request_id` returns the
   same check. The checkers are told in-app. The check names the medicines, not a client.
3. **Stock-take corrections** to a marked medicine wait for an Org Admin other than the person who
   finalised. Nothing is applied until then. This works even where one pharmacist runs the store.
4. **Register** per medicine per store (GET `pharmacy/controlled-register/?store=&drug=`). It lists
   every movement in order, with the running balance, who moved it and who checked it. Stock that
   predates the ledger is shown as a first "balance before the ledger" row. A dispense names the
   client, so the register is shown on screen or as Preview / PDF only, never a spreadsheet. Every
   opening is a VIEW entry, plus one for each client named. Its layout is the facility's own.
   **VERIFY** the prescribed format of a controlled-drug register before relying on it as the
   statutory register.

Inventory, not patient data: no FHIR resource, no `EpisodeOfCare` hook. Reversibility: cheap.
The tables are additive and a held change never moved stock. A confirmed change is an ordinary
movement, corrected by an ordinary adjustment.

### 2026-12-09 (cont.) — structured dose on medication orders

On the owner's selection of 2026-12-09 (item 4, "structured dose"; mapping stated before building, §7).

1. **Amount and unit.** A new order's dose is an amount (more than 0, up to 3 decimal places) and a
   unit from the served `medication-dose-unit` value set (`care_pathway 0085`). That set holds UCUM
   codes from hl7.fhir.r4.core 4.0.1 `ValueSet-ucum-common`: mg, g, ug, mL, [iU], mmol, meq, {tbl}.
   The order's dose text is written from them (`PrescriptionItem.dose_value`, `.dose_unit`,
   `clinical_encounter 0018`).
2. **Text where there is no unit.** A dose in a unit outside that set (capsules, drops, puffs) is
   written as text, as before. No UCUM annotation is invented for it (§6). Orders placed earlier
   keep their text dose.
3. **FHIR.** `MedicationRequest.dosageInstruction.doseAndRate.doseQuantity` (value, unit, system
   `http://unitsofmeasure.org`, code) when structured. The depot example carries one. Not sent to
   the SHR (2026-10-23).

Reversibility: cheap. Two nullable fields; no signed order changes.

### 2026-12-09 (cont.) — pack sizes, unit cost and stock value

On the owner's selection of 2026-12-09 (item 4, "pack size + unit cost"). `apps/pharmacy/valuation.py`.

1. **Pack size** per medicine, for the organisation (`MedicinePack`, `pharmacy 0013`, RLS). It sets
   the unit stock is counted in (tablet, capsule, vial, ampoule, bottle, sachet, patch, mL, g,
   unit) and how many come in a pack. Pharmacy staff or an Org Admin set it on Stock & receiving →
   Pack sizes (GET / POST `pharmacy/medicine-packs/`). A delivery line may give `packs`, and its
   quantity must then be packs × pack size. Stock on hand stays in base units.
2. **Unit cost.** A delivery line may give a cost per unit (KES), kept on its RECEIPT movement. A
   batch's cost (`DrugStockItem.unit_cost`) is the weighted average of what was received into it
   with a cost. A batch whose earlier units had no cost takes the new cost, because no average can
   be made. A transfer carries the source batch's cost to the destination batch the same way.
3. **Stock value** per store (GET `pharmacy/stores/<id>/value/`): on hand × unit cost by batch,
   with a costed total. Batches with no cost are counted and listed, never valued at zero. It is
   open to finance staff (`finance.manage`) and the Org Admin, and every opening is audited.
   Dispensing and charging are unchanged: the price charged is still the tariff's.

Inventory, not patient data: no FHIR resource, no `EpisodeOfCare` hook. Reversibility: cheap.
Nullable fields and an additive table; no record changes.

### 2026-12-09 (cont.) — ward stock requests

On the owner's decision of 2026-12-09. `apps/pharmacy/requests.py`, Pharmacy & medication → Ward
stock requests (`/clinical/pharmacy/requests`).

1. **Asking.** Clinical or pharmacy staff (or an Org Admin) name the store asking, the store asked,
   and medicines with quantities (POST `pharmacy/stock-requests/`, idempotent on
   `client_request_id`). Both stores come through the caller's branch-scoped queryset. Pharmacy
   staff at the supplying store's branch are told in-app (stores and counts only).
2. **Issuing is a transfer.** The pharmacist issues a request, whole or in parts, as an ordinary
   transfer naming it (`stock_request` on POST `pharmacy/transfers/`), from the store asked to the
   store asking. The screen suggests batches first-expiry-first and the pharmacist can change each.
   Each medicine is issued only up to what is still asked for. A controlled medicine still waits
   for its second person. The request is Part issued until every line is, then Issued, and the
   person who asked is told in-app.
3. **Cancelling** (the person who asked, or pharmacy staff) needs a reason and leaves what was
   already issued in place. Requests are never edited or deleted.

Inventory, not patient data: no FHIR resource, no `EpisodeOfCare` hook. Migration `pharmacy 0014`
(models + RLS). Reversibility: cheap. Additive; stock moves only through the transfer ledger.

### 2026-12-10 — UX fixes: confirmations, double clicks, stale screens, silent errors

From a read-only sweep of the frontend. Each item fixes existing behaviour; nothing new is captured.

1. **Confirmation before what can't be undone:** carrying out an erasure request; closing an episode
   from the client snapshot (it cancels the episode's open tasks and ends an unsigned triage, as the
   Outcomes → Discharge path already warned); retiring a medication-history entry; ending a
   care-team membership; cancelling an SHA fingerprint request; removing a line from a claim.
2. **One click, one write:** risk-finding decisions, episode close / new episode, restrictive-practice
   checks, debrief and end, and withdrawal "unable to score" are disabled while saving.
3. **Nursing (MAR) page:** switching client no longer shows the previous client's admission and MAR
   until the new one loads, and a slow earlier answer can't overwrite a newer one.
4. **Errors shown, not swallowed:** risk findings to review, findings already on record in triage,
   dispense history on the Pharmacy page (warns to check before dispensing again), visit consents,
   withdrawal scales. The controlled-medicine check list shows "Loading…" rather than "Nothing
   waiting" before it has loaded.
5. **Labels:** inputs that had only a placeholder (consent and capacity, signatures, legal forms,
   signed copies, LIMS) now carry an accessible name.

Not clinical data capture; no FHIR change. Reversibility: cheap — presentation only.

### 2026-12-10 (cont.) — verification fixes: SHA claim lock, security log, discovery, attachment types

From a read-through of the code against the CITRAMAC backlog. Each item fixes existing behaviour.

1. **An SHA claim is sent once at a time.** `insurance_claims.workspace.submit_claim` takes a
   per-claim lock (`sha-claim-submit:<id>`, the shared cache, 10 minutes) before calling the HIE, so a
   double click or two cashiers can't send the same claim twice. A second send while the first is
   running is refused with "already being sent". The lock is released when the send ends.
2. **The security log shows every security event.** Audit log → category Security now includes
   failed sign-in codes (`MFA_FAILED`), lockouts (`ACCOUNT_LOCKED`), refused requests
   (`ACCESS_DENIED`), failed tenant discovery and support access, besides sign-ins and erasures. They
   can be filtered by action in both audit log screens.
3. **An unregistered email at sign-in is logged** as `DISCOVERY_FAILED` (domain only, never the
   address), as an unclaimed domain and a rate-limited attempt already were.
4. **Client attachments are PDF, PNG or JPEG only**, and their content must match their name
   (`practitioner_profile.file_type_problem`, the check signed copies and credential documents
   already use). Previews are served inline, so an HTML or SVG file is now refused at upload, not
   only at preview. Files uploaded earlier are unchanged.

Not clinical data capture; no FHIR change. Reversibility: cheap. No record changes.

### 2026-12-10 (cont.) — whole-repo audit fixes

From a whole-repo audit the same day ("fix all"). Each item fixes existing behaviour.

1. **Allergies follow the client again.** 2026-12-08 made `AllergyRecord` branch-scoped, so an allergy
   recorded at one branch was hidden from a prescriber at the client's other branches: no hard stop.
   It keeps the branch it was written at (`STAMPED`) and is seen wherever the client is.
2. **The MAR offers no dose time from before the order was placed** (`interventions.slot_times`), so a
   new order no longer shows earlier doses as late or missed, and none can be charted against them.
3. **Discharge time** can't be in the future (it freed the bed but kept charging bed-nights).
4. **Safety plan 72-hour contact** and **staff access windows** are shown and sent in local time. The
   contact box moved the appointment 3 hours and messaged the client on every pass through it; an
   access window ended 3 hours late.
5. **Client pages remount per client** (Allergies, the intervention page), so the previous client's
   data is never shown under the next client's name.
6. **Branch roles.** A signed-in user working across all branches counts only organisation-wide roles;
   a role held at one branch no longer opens every branch (`context.is_user_branch_scope`). Celery and
   management commands still count every role.
7. **Sign-in.** A correct password takes back only its own attempt from the per-address counter, so
   one valid account can't reset it between guesses at others.
8. **Staff roster.** Staff other than the Org Admin, the Auditor and Super Admin see colleagues' names,
   roles and branch only: no email, phone, account status or access window.
9. **Closing an episode** locks the episode, so two people closing it together record one outcome.
10. **Legacy `ipd/mar/` route** takes only the order's dose times, and each once.
11. **Controlled stock-take.** A declined check is final: a recount and a new finalise ask the Org Admin
    again. While a check waits, the stock-take can't be recounted, so what is approved is what was shown.
12. **Bed-nights** re-read the stay under lock, so a discharge signed just after midnight stops the
    next night's charge.
13. **SHR** shares encounters from the start of the consent's facility day (a UTC date dropped visits
    opened between midnight and 03:00).
14. **Audit seal check.** Nightly: every seal's link and key, plus the rows of the last 7 days' seals
    and of one in every 28 days of older ones (each seal re-read within 28 days), so the check no
    longer grows past the task's time limit. A full check: `integrity.verify()` from a shell.
15. **CI:** the npm vulnerability gate fails when `npm audit` itself fails, instead of passing.
16. **Money.** Once a payer decides, a claim covers only its approved amount; the shortfall becomes the
    client's balance (it was owed by no one). A client's own payments go first to medicines and tests
    waiting to be handed over, so paying for today's order is not swallowed by an older debt.
    **Owner to confirm** both rules; a shortfall can still be waived.
17. **Removed:** `infra/docker-compose.prod.yml` (the servers run k3s).

**Host nginx (not in the repo).** Each server's nginx served all of `/media/` straight from
`/opt/citramac/mediafiles`, where every upload goes: a client attachment, credential document or ODPC
evidence file whose path was known could be fetched without signing in. It now serves only
`/media/platform/`, `/media/organizations/` and `/media/avatars/users/` (branding and staff photos)
and returns 404 for the rest of `/media/`; everything else is served by the app, signed in and
audited. Done on both servers 2026-12-10 (backups `/root/demo.citramac.com.conf.bak-media-20261210`
and `/root/app.citramac.com.conf.bak-media-20261210`). Demo had 5 client attachments, 5 credential
documents and 1 ODPC evidence file reachable that way; live had only platform branding.

FHIR: unchanged. Reversibility: cheap. No migration and no record changes.

### 2026-12-14 — DHA gap register: API throttling, script CSP, start/stop events, export counts

From the gap register's open items that need no owner decision. Status per gap:
`docs/security/DHA_GAP_TRACKER.md`.

1. **G19.** Every API view is throttled by default (600/min per user, 120/min per address before
   sign-in; `THROTTLE_USER`, `THROTTLE_ANON`). DRF throttles now key on the address our own
   proxies saw (`NUM_PROXIES` = `TRUSTED_PROXY_COUNT`): unset, they keyed on the client-chosen
   `X-Forwarded-For`, so the HIE callback limit could be dodged. Test settings raise both rates.
2. **G20.** No inline script except on the Django Admin and the Swagger UI.
3. **G31.** `backend/gunicorn.conf.py` writes `SYSTEM_START` / `SYSTEM_STOP` (`sysadmin_audit 0015`).
4. **G33.** Every CSV / Excel download is an `EXPORT` row with its row count per sheet; the client
   billing CSV records its row count.

Not clinical data capture; no FHIR change. Reversibility: cheap. One choices-only migration.

### 2026-12-14 (cont.) — SHA e-claims: what SHA holds follows the claim and the record

From a review of `insurance_claims` ("do e-claims better"). Each item fixes existing behaviour.

1. **A line removed from a claim is removed from SHA's claim first** (`PATCH /claims/lines`, published
   in `eclaims.openapi.json`). Before, a submission that failed after pushing lines (e.g. a wrong
   discharge OTP) left them on SHA's claim, and removing one here billed SHA for it anyway. SHA's
   refusal (a per-diem line, a closed visit) keeps the line and says why. A line SHA accepted without
   returning its id can't be removed from here.
2. **A withdrawn diagnosis is taken off SHA's claim** (`PATCH /claims/diagnoses`) on the next sync:
   entered in error, ruled out or flagged for re-coding. A diagnosis later resolved or made historical
   stays: it was true of the visit.
3. **Each diagnosis is recorded and audited as SHA accepts it.** Before, a failure part-way lost the
   record of those already sent (a retry sent them again) and their `HIE_DISCLOSURE` entry.
4. **One send at a time per claim.** Sync, resubmit and line removal take the same lock as submit
   (`sha_claims.sending`), so they can't post the same lines twice.
5. **Diagnosis check and snapshot follow the SHA visit.** The finance checklist needs a coded
   diagnosis from this visit (the only ones sent); `diagnoses_snapshot` lists what SHA was sent.
6. **A rejection taken back is owed by SHA again.** SHA REJECTED set the approved amount to 0, and an
   appeal or approval afterwards kept it: the client was billed for everything and SHA's remittance
   refused. Leaving REJECTED clears it (SHA's amount fields are undocumented, VERIFY `proposedValue*`,
   so an SHA approval is of the claimed amount), and `adjudicated_at` clears when the claim is back
   with the payer.
7. **Remittances** carry the facility's date (UTC's was a day behind before 03:00), and the same
   payer reference can't be posted twice on one claim.

8. **A rejected SHA claim keeps its charges** (owner: "fix all", 2026-12-14). SHA can approve it on
   appeal, so they are not put on a second claim; meanwhile they are the client's to pay, as for any
   rejection. Other payers' rejections still release their charges. **Owner to confirm.** Not
   handled: a client who pays after the rejection and an approval on appeal leaves a credit that
   finance refunds by hand.
9. **Locks.** Recording a payer's decision and a pre-authorisation decision lock the row (two clerks
   both recorded one); a pre-authorisation request locks its line, and for SHA takes the send lock
   (a double click raised two preauths at SHA), as does removing a document from SHA's claim.

Not clinical data capture; no FHIR change. Reversibility: cheap. No migration, no record changes.

### 2026-12-16 — permission-aware clinical routes

From the permission-catalogue audit:

1. Clinical navigation stays filtered by the user's active-branch permissions, and direct clinical
   routes now check the same permission codenames before mounting a feature page. A route with no
   declared access policy fails closed. My Tasks, profile, feedback, manual and notifications
   remain available to signed-in staff; the clinical landing page routes each person to an allowed
   module. Org Admin retains its fixed administrator access.
2. The route guard waits for the current user's permission profile. If it cannot be loaded, the
   feature page stays closed and the user can retry. Hiding a link or guarding a client route is
   not the security boundary: every API continues to enforce its own module or view permission.
3. The Auditor can open the audit log and shared staff utilities, but not Org Admin-only download
   requests. API endpoints without a `ModuleAccess` route rule must keep an explicit view-level
   check; new sensitive API routes need a permission-coverage test.
4. No permission codenames were added. `clinical.risk_alerts.receive` remains in the catalogue but
   has no runtime notification path yet; do not treat it as an effective notification permission
   until the owner confirms the clinical notification behaviour. `platform.*` permissions remain
   placeholders and grant no console access.

Not clinical data capture; no FHIR resource or record change. Reversibility: cheap. Route guards,
permission metadata and a choices-only description migration.

### 2026-12-19 — DHA HIE connectivity and error handling; UAT readiness

On the owner's request ("improve connectivity and error handling, following DHA's guidelines")
with sandbox access. Research first: the six live specs were compared with `hie_spec/openapi/` and
found structurally identical (latest changelog entry 28 Sep 2026). Five guides vendored empty are
real pages and were re-extracted, including `goLive.md` (the UAT checklist). The rest of the empty
guides are placeholders on DHA's site too, so DHA publishes no error-handling or retry guidance.
The rules below follow the error schemas in the specs and §4/§5 of this guide (`hie_spec/SOURCE.md`,
"Re-check, 2026-12-19").

1. **Transport** (`hie_api.py`). One pooled HTTPS session per process and thread. The connect and
   read timeouts are separate (`HIE_API_CONNECT_TIMEOUT_SECONDS` 10, `HIE_API_TIMEOUT_SECONDS`).
   Failures are classified as:
   - *never sent*: connect timeout, DNS failure or refused connection;
   - *sent, no answer*: read timeout, dropped connection, 502 or 504.

   Only the second case leaves the outcome unknown (`HieError.sent` / `outcome_unknown`).
2. **Retries (§5).**
   - A GET or a `retry_safe` call makes up to `HIE_API_MAX_ATTEMPTS` attempts (3; it was 2) on a
     transport failure, 408, 429, 500, 502, 503 or 504.
   - Waits are backoff 0.5 / 1.5 / 3 s with jitter. `Retry-After` is honoured up to
     `HIE_API_MAX_RETRY_WAIT_SECONDS`, all within `HIE_API_RETRY_DEADLINE_SECONDS`.
   - A write is repeated only when it was never sent.
   - A 401 refreshes the token once.
3. **Connection guard.** After `HIE_API_BREAKER_THRESHOLD` (5) consecutive transport failures, 502s
   or 504s, calls are refused at once for `HIE_API_BREAKER_COOLDOWN_SECONDS` (60), and each refusal
   is logged. Staff see "not sent" rather than waiting out timeouts. A 503 does not count, because
   biometrics answers 503 for "workstation not live". Saving the settings or a successful Test
   Connection resets the guard.
4. **DHA's error body is used in full.**
   - Fields read: `error`, `message`, `details[]`, `code`, `source`, `trace_id`.
   - Each status gets a plain hint (401/403/429/5xx).
   - Staff see a reference: the DHA trace id, or `HIE log xxxxxxxx`. The Super Admin log can be
     searched by it.
   - A 2xx answer that is not JSON (a wrong base URL serving a web page) is a failure, not a
     success.
   - A sign-in answer that is not JSON is reported. A token without `expires_in` is reused for 5
     minutes.
   - Test Connection warns when the base URL is not https or does not end in `/api/v1`.
5. **No HIE call inside a database transaction.** Ten SHA/SHR functions held row locks across
   network calls, and they lost the HIE log row of a refused call on rollback. Those functions:
   - OTP visit;
   - biometric start, refresh and cancel;
   - close visit;
   - preauth request;
   - SHR consent request, verify and close.

   Each now takes a cache lock (`hie_api.exclusive`; a second click is told to wait) and writes in
   short transactions, which is the pattern `submit_claim` already used.
6. **A claim line that got no answer is not sent twice.** It is marked `unconfirmed`. The next sync,
   or a removal, first reads SHA's claim (`POST /claims/preview`) and does one of two things:
   - adopts SHA's line id when the intervention, price and quantity match;
   - otherwise clears the mark so the line is sent again.

   A submission that got no answer, or was retried, is checked on SHA's payer preview
   (`GET /claims/preview/payer?provider_claim_no=`). If SHA has it, it is recorded as submitted,
   not as failed.
7. **Status callbacks are repaired, not duplicated.**
   - `ShaCallbackRegistration` (new) keeps each branch's `endpoint_id` / `operation_id`, because the
     HIE's list hides paused records.
   - Registering again resumes a paused registration, PATCHes a changed address, FR code or
     environment, and adds a missing `status_changed` operation. The guide allows one endpoint per
     entity type per facility.
   - "Check callbacks" (GET on the same route) reads the HIE's records and lists what the guide's
     troubleshooting section says stops callbacks arriving.
8. **SHR storage is confirmed.** `POST /shr/bundles` answers "accepted and queued", not "stored".
   - "Confirm in national record" reads each resource back (`GET /shr/patient-records?_id=` under
     the consent token and the practitioner's PUID) and sets `FhirResourceCache.confirmed_at`. The
     read is audited.
   - A send that got no answer and turns out to be stored is recorded as sent, and its
     `HIE_DISCLOSURE` is audited.
   - A bundle that never connected stays queued and is retried in 5 minutes without using an
     attempt.
9. **`dha_uat_probe`** (read-only) checks, in order:
   - sign-in, with the configuration warnings;
   - the Facility Registry per branch;
   - callback health;
   - the SHR R / PSY / SUD labels;
   - with `--id-type/--id-number`: the Client Registry, eligibility and intervention lookups. It
     prints the coverage statuses seen, which settles VERIFY item 3.

Migration `dha_interop` 0013 (`0013_callback_registration_shr_confirmation`) adds one table and one
nullable column. Not clinical data capture; no FHIR resource change. Reversibility: cheap. Remove the
settings to return to the defaults. The migration is additive.

**Not yet built — owner to schedule** (`goLive.md`, UAT checklist; all published in
`eclaims.openapi.json`). These are not half-built here (§7):
- add, retire and switch interventions on an active visit (`/claims/interventions`), for PHC and SHIF;
- benefits and sub-benefits coverage (`/patients/benefits`);
- specialized preauths (surgical, oncology, renal) and multi-session preauths
  (`claims__process__preauths__multisessionPreauths.md`);
- preauth cancellation (`/preauths/cancel`);
- emergency claims for ECCIF (`/claims/emergency`);
- claim doctors (`/claims/doctors`);
- covers (`/authorizations/covers`).

The UAT demo is booked with DHA's integration team (address in `goLive.md`) once these exist.

### 2026-12-19 (cont.) — the DHA HIE call log: complete, attributed, grouped by service

On the owner's request ("fix and update DHA call logs from client registry, facility registry,
practitioner registry, e-claims and more").

1. **Who made each call.** `ShaTransactionLog` now records two things:
   - `actor_user_id`, the signed-in user, taken from the audit context;
   - `request_id`, the request's `X-Request-ID`, which also appears on the audit entries that same
     request wrote.

   Both are empty for scheduled work such as the SHR outbox.
2. **Logged before it is sent.** The row is saved as PENDING before the request goes out, then
   updated with the result. A call whose process stops before the HIE answers no longer disappears.
   The log shows it as **Interrupted** (still PENDING after 5 minutes) with "outcome unknown".
   A call refused because no credentials exist is logged as "Not sent".
3. **Under its facility.**
   - Facility Registry checks of a branch, callback registration and Client Registry searches now
     record the branch.
   - These calls still run as the platform service account, with no facility headers; the branch
     only labels the log row.
   - Health Worker Registry checks and stand-alone FR-code lookups have no branch to name and stay
     at organisation level.
4. **Grouped by DHA service** (`ShaTransactionLog.SERVICES`): Authentication, Facility Registry,
   Client Registry, Health Worker Registry, SHA eligibility and benefits, SHA e-claims and
   pre-authorisation, status callback registration, and Shared Health Record. A test checks that
   every transaction type belongs to a service.
5. **Super Admin log.**
   - Filters: service, status (including Interrupted), period, and search by trace id, `HIE log`
     reference, request id or endpoint.
   - Each row shows the organisation, branch and staff member.
   - It shows up to 200 rows and the total count of matches.
   - Bodies stay redacted and are not shown (2026-12-03).
   - Indexes were added on time, type and organisation.
6. **Timeouts upstream of the HIE.** A DHA call with its retries can take about 75 s (sign-in and a
   first attempt at 30 s each, with repeats held to the 40 s retry deadline). Two limits were
   shorter:
   - gunicorn's default 30 s worker timeout;
   - ingress-nginx's 60 s proxy timeout.

   Either cut the call off with a bare 502 and no log entry. Changes:
   - `gunicorn.conf.py` sets `timeout = 120`.
   - The ingress sets `proxy-read-timeout` / `proxy-send-timeout` to 150.
   - A repeat attempt's read timeout is held to what is left of the deadline.
   - **Owner:** the VPS host's own nginx, in front of the cluster, is not in this repository. Its
     `proxy_read_timeout` needs to be at least 150 s too.
7. **Removed** the unused `POST /api/v1/patients/<id>/insurance-coverage/verify-sha` placeholder. It said
   "Phase 6 stub" and made no call. SHA eligibility is `sha_eligibility.check_eligibility`.

Migration `dha_interop` 0014 (`0014_transaction_log_actor_request`) adds two columns and three
indexes. Not clinical data capture; no FHIR change. Reversibility: cheap.

### 2026-12-19 (cont.) — roles and permissions: duplicates removed, names that survive a rename

On the owner's request ("some permissions are the same as roles in Org Admin … research and
improve") and their choices of the same day. Research: reading `apps/accounts/catalogue.py`,
`module_access.py` and every place code names a role. Findings:
- two legacy roles duplicated standard ones;
- two permissions were always given with another, and one permission read like a job title;
- three places still went by a role's *name*, which an Org Admin can change.

Least privilege (the 2026-12-03 decision that each module opens only with its permission)
decided the direction of each merge.

1. **Folded permissions** (`accounts 0035`):
   - `records.identity.merge` → `records.registration`: merging a temporary record is part of
     registration.
   - `documents.financial` → `finance.manage`: the invoice / statement document is part of
     managing billing.

   The two descriptions say so, and `catalogue.FOLDED_PERMISSIONS` records the mapping.
   - A role that held a folded permission without its replacement loses that one ability; it
     is not given the wider one. The migration prints each such role.
   - A role that held only the replacement now has the folded ability as well.
   - Org Admins can no longer give one without the other (owner's choice).
2. **"Admitting officer"** is relabelled "Decide admissions as the admitting officer". The
   codename is unchanged.
3. **Duplicate roles merged** (`catalogue.MERGED_ROLES`):
   - Therapist → Clinical Psychologist/Therapist;
   - Billing Clerk → Cashier/Billing Clerk.

   An organisation's legacy copy is merged only when its permissions equal the standard role's:
   every assignment moves across at the same branches, and the duplicate is retired. Where an
   Org Admin made them differ, nothing moves (printed). The shared definitions stay.
4. **Configured role names survive a rename** (`access.role_names` / `roles_named`). A standard
   role answers to:
   - its current name;
   - its standard name;
   - the name of any role merged into it.

   This is used by:
   - Statutory legal forms (`LEGAL_FORM_CATALOGUE`). The catalogue now takes `signer_permissions`
     (codenames, preferred) besides `signer_roles`. This settles the 2026-11-03 open item:
     names keep working, and permissions are offered.
   - Team tasks (`care_pathway/task_teams.py`). "Your team" in the attention list and team
     notifications match a role's names, and `TEAM_ROLE_KEYS` maps team names to roles by key.
     Unassigned psychiatric reviews are owned by "Psychiatry", which matched no role ("Psychiatrist"),
     so they reached nobody's team list. They now reach psychiatrists, still only at the branches
     the request may see.
5. **Org Admin → Roles & Permissions** shows a "Same permissions" notice on a role whose
   permissions exactly match another active role's, with links to it. This is fine for different
   jobs that start alike (Clinical Officer and Doctor). Otherwise holders should get one role.

Not changed:
- Supervisor and Clinical Supervisor are different by design (2026-12-04).
- Counsellor and Clinical Officer are different jobs, with a different regulator.

Migration `accounts 0035` is data only. Not clinical data capture; no FHIR change.
Reversibility: cheap for the permissions (the reverse recreates them and gives them to every
holder of the replacement). Merged roles are not split again.

### 2026-12-19 (cont.) — medication orders and administration: audit fixes

On the owner's request ("what else can we improve, medication and medication orders" → "fix
all"). A read of prescribing, the MAR, depots, discharge and pharmacy found eight defects;
each is fixed here. The missing features listed in that review (pregnancy warning, admission
reconciliation, pharmacist verification, controlled-drug witness at dispense, balances owed,
returns, recalls, labels) are later rounds. Interactions, maximum doses and QTc still need a
formulary the owner chooses (VERIFY, unchanged).

1. **A dose charted twice through the unscheduled route** (`interventions.check_dose_timing`,
   called for every given dose, with the order locked):
   - stat: once only, across the order and the orders it replaced; a further dose needs a new
     order;
   - depot: not again within 24 h, as the depot clinic already refused;
   - regular: an unscheduled dose, or a round dose after an unscheduled one, given within the
     order's shortest gap between rounds (`shortest_dose_gap`, wrapping midnight; QDS 4 h, BD
     12 h, once daily 24 h) needs a reason (`early_reason`). The reason is kept on the dose
     (`MedicationAdministration.early_dose_reason`, `ipd_ward 0017`) and shown on the MAR.
     Consecutive round doses need nothing, even after a late one. PRN keeps its written maximum.
   These are timing rules taken from the order's own schedule, not clinical dose limits.
2. **Orders naming an ingredient could not be dispensed** (stock is held as products). The
   pharmacist chooses a product the organisation recorded as containing only that ingredient
   (`ProductIngredient`; a combination product is not offered). `GET
   pharmacy/dispense/products/` lists them with stock on hand. The dispense keeps which product
   was handed over (`DispenseRecord.dispensed_drug`, `pharmacy 0015`). Receiving an ingredient
   code as stock is refused.
3. **Discharge did not stop orders.** Signing the first discharge stops each ward order a STOP
   or CHANGE line names (reason text "Stopped at discharge"; no HL7 status-reason code fits, so
   none is invented). A line's order must be one of the admission's; STOP and CHANGE need one.
   The form lists only orders in force (active or on hold), with the course length.
4. **Missed doses.** Dose times with nothing charted are on the client's attention list (they
   are not MAR rows until charted). An hourly task (`record-missed-doses`) keeps a regular dose
   time more than 24 h past with nothing charted as a MISSED row, instead of it leaving the
   MAR's 24 h window unrecorded. A missed dose can still be charted late.
5. **A declined telephone / PRN order stayed active.** It is now stopped ("Declined by the
   prescriber"), so it leaves the MAR, pharmacy and depot list; R4 exports it as `cancelled`
   when nothing was given. An unconfirmed one exports as `draft` and is marked on the depot list.
6. **`ipd/mar/` accepted a dose with no order**, so with no checks. It is refused. The Nursing
   care page charts against orders with the client record's MAR panel.
7. **Dispensing without `client_request_id`** could hand a medicine over twice on a retry. It is
   required.
8. **A dispense with no tariff line went unnoticed at the counter.** The pharmacist is told (the
   dispense's `charged`), the server logs it, and finance sees it under "not charged" as before.
   A FEFO stock change now updates the batch's `updated_at`.

Also: duplicate-therapy warnings cover the client's outpatient orders in force, not only this
admission's. They match by name, code or a shared ingredient, and skip stopped or completed
orders.

Migrations `ipd_ward 0017` and `pharmacy 0015` add one nullable / blank column each. FHIR:
MedicationRequest.status `draft` for an unconfirmed order. Reversibility: cheap; no data is
rewritten except declined orders, which are stopped from now on.

### 2026-12-21 — clinical meeting of 2026-12-18 (Mary and Evans): registration, triage, priority actions, safety plan, care plan, fees

From the meeting notes and their task list. Owner's choices of 2026-12-21:
- a recommended assessment must be **completed or assigned** before triage is signed;
- the consultation fee is **charged at registration**;
- the belongings check is asked **when admission is chosen**;
- **build everything not waiting on others**.

Left out: moving the subway line (deferred to pilot feedback) and the phase-2 SNOMED / laboratory
items. Process diagram (item 34): `docs/triage-next-step-process.md`.

1. **Registration.**
   - The tab is "Routine registration".
   - The address is structured (`client_registry 0036`): a Kenyan postal address (P.O. Box, postal
     code, town, county — town and county required), an international one, or no fixed abode.
     `Patient.address` stays as the composed one-line text.
   - The next of kin records a power of attorney and, for "Other", the relationship.
   - Allergies are no longer asked at routine registration. Emergency registration keeps its
     question.
   - The section is "Referral and payment".
   - FHIR: `Patient.address` (Kenya: `line` "P.O. Box N", `city` town, `district` county,
     `postalCode`, `country` "KE"; international: `line`/`city`/`state`/`postalCode`/`country`).
     The power of attorney is in `Patient.contact.relationship.text` only. **VERIFY** a coded
     relationship with DHA before using one.
2. **Dashboard and caseload.**
   - The four My Work boxes are emphasised.
   - The caseload has a PCA column with the client's open priority clinical actions.
   - The banner shows the diagnosis (clinical staff only) and the open-action count.
   - Triage that has not been started reads "Start".
3. **Triage v5** (`RULES_VERSION 2026-12-21.1`; served sets in `care_pathway 0087`):
   - **Orientation** is "Oriented to time, place and person / Partially oriented / Disoriented /
     Unable to assess". *Partially oriented* is treated like *disoriented*: the same finding, and
     ORANGE. **VERIFY** with the clinical lead.
   - **Wording and fields.**
     - The serious-harm and immediate-danger options say "to others".
     - The consent-to-vital-signs box is removed.
     - The chaperone list gains "Other" (described).
     - The informant list gains "Parent".
   - **Named observer** (RED/ORANGE): a role is required (staff picked from the list, family, or
     other), and the relationship is required for family or other.
   - **Belongings check** is its own section, required when an admission assessment is chosen or a
     ward bed is the safe location. It has:
     - yes/no and the staff member who did it;
     - the items removed (checklist with "None");
     - where they are stored.

     The item list `triage-belongings-item` is a **starter list until Evans supplies the
     facility's**; changing it is a data change.
   - **Allergies** are recorded in triage (AllergyIntolerance). When someone other than the client
     answered, the records are `verificationStatus` unconfirmed with the source recorded as a
     third-party report (`THIRD_PARTY_REPORT`), and intake asks for them to be confirmed with
     the client.
   - **Before signing**, the clinician ticks that the recommendations were discussed and that the
     client agrees to proceed and pay (asked only when the client is present).
   - **Sign-off gate.** Each recommended priority assessment must be assigned (registered as a
     task, or raised by the signature), or the clinician records why it is not needed (≥10
     characters). The evaluation lists what is still pending.
   - **Duplicates.** A psychiatric review already raised for the triage is not listed again among
     the tasks raised by signing. H does not raise a second urgent medical review when Section N
     already has one. When the withdrawal review is due, it is the one psychiatric review raised.
4. **Priority Clinical Actions.**
   - A journey stop between triage and intake.
   - Signing a v5 triage goes there.
   - Each open assessment from the triage is listed with a link to where it is done.
   - It is a view over `Task` (FHIR R4 `Task`). No new resource.
5. **Safety plan.**
   - The six sections use Stanley–Brown plain wording, with a staff prompt under each.
     The Kiswahili labels are unchanged; **VERIFY** a translation.
   - Edits save in order, and signing waits for them.
   - Signing is at the bottom, as "Sign safety plan".
   - "Unable to establish a safety plan with the client" records a reason and a revisit time
     within 7 days (`care_pathway 0088`). The Safety Plan tasks stay open, due then, and signing
     the plan later completes them.
   - FHIR: the plan stays a `CarePlan`; the deferral is its audit trail, not a new status.
6. **Observation and safety.** The latest observation set (usually triage's) is shown read-only.
   A new set is recorded only on request, so vital signs are not asked twice.
7. **Care plan.**
   - "Suicide risk assessment" now belongs to the safety action, and "Immediate emergency
     intervention" to medical review.
   - Tasks raised by the signature itself (urgent medical review, psychiatric reviews, referral)
     join the episode's care plan like Section N tasks.
   - A task needing a coded outcome is still never completed by the plan.
8. **Fees** (`care_pathway/entry_fees.py`). Each fee is a `ChargeItem` priced from the facility
   tariff by service name. No amount is in code: set "Consultation" and "Assessment" in Org Admin.
   - Registration charges "Consultation" once per client per facility day. Unidentified and
     unknown emergency arrivals are not charged at the door.
   - Signing triage with further assessment agreed (`m_consent`) and tasks raised charges
     "Assessment", less that day's consultation (5,000 − 1,000 = 4,000 top-up).
   - An inpatient admission the same facility day voids the assessment charge. If the client was
     admitted earlier that day, none is raised. A later day is not waived.
9. **Spell check and autocorrect** are on for free-text boxes, and off for names and identifiers.
10. **Client status** (item 5, `client_registry/care_status.py`). The Client Registry and My
    Caseload show one status: Admitted, Outpatient, Follow-up (discharged from a stay, episode still
    open) or Discharged (no open episode). The registry shows the triage-queue states in its place
    while a client is in the queue. Inpatient / outpatient stays the separate setting column. It
    is derived from `Encounter` and `EpisodeOfCare.status`, with nothing stored. The terms are
    provisional until the pilot confirms them.
11. **Facility settings** (item 33, `care_pathway/facility_settings.py`, `tenancy` migration; Org
    Admin → Wards & beds):
    - **Waiting areas.** The facility's own list for "Where the person waits". Standard areas can
      be renamed or hidden, and custom ones added (codes `AREA_…`). The served set is overlaid per
      organisation, and so are labels on records. `WARD_BED` keeps its admission meaning.
    - **Default category.** The patient category a new registration starts with.
    - Every change is audited. This is organisational configuration, with no FHIR change.

Reversibility: cheap.
- The migrations (including `tenancy` for item 33) add nullable or blank columns only.
- `0087` rewrites three served sets and has a reverse.
- The fees are switched off by deactivating the two services.

### 2026-12-21 — registration address formats, patient address purpose and POA evidence

On the owner's confirmation of 2026-12-21:

1. The structured address enhancement keeps `PatientAddress` as the source of truth for
   current residential and postal addresses, tenant-scoped to the Patient. Legacy flat address
   fields remain for older records and are synchronized only by the shared address service.
2. Local Kenyan addresses use `Patient.address.line` for the PO Box, `city` for town and
   `district` for county. International addresses use `line`, `city`, `state`, `postalCode`
   and `country`. No identifier or terminology code is invented.
3. `PatientAddress.format` is independent of address purpose. A Patient may have at most one
   current `RESIDENTIAL` and one current `POSTAL` address.
4. FHIR R4 emits one `Patient.address` per current structured address. Residential addresses use
   `type=physical` and `use=home`; postal addresses use `type=postal`. Legacy-only records retain
   their prior FHIR mapping.
5. POA verification is local workforce/legal metadata on the existing `EmergencyContact`
   relationship, with a staff member and timestamp, and requires a client `Attachment` as evidence.
   It is not legal guardianship. `DocumentReference` publication remains unenabled until the
   national IG supplies the profile and document-type binding. **VERIFY:** obtain that binding
   before claiming outbound HIE support.

The address and POA fields are additive; existing patient and contact records are not rewritten.
Reversibility is cheap for these additive fields. Signed clinical records are unchanged.

### 2026-12-22 — gaps closed against the two 2026-12-21 entries

The meeting entry and the address / POA entry were checked against the code. Fixed:

1. **Addresses.**
   - The shared address service (`client_registry/addressing.sync_legacy_address`) also fills the
     meeting-2026-12-18 parts (P.O. Box, town, street, city…), and `Patient.address` is the
     composed one-line text again, in the registration screen's Kenyan form
     ("P.O. Box 123-00100, Nairobi, Nairobi County"). Registration therefore opens a client's structured address
     for editing, rather than empty or stale parts.
   - A registration payload with an `addresses` list does not also apply the flat parts.
   - Flat parts sent back unchanged leave the structured address alone. A different flat address
     is the client's new one: the structured rows stop being current and stay as history, so
     the screens, documents and FHIR no longer show an address the clerk has just changed.
   - Merge: the identified record's current address wins. The temporary record's current address
     for the same purpose stays on the stub, so the one-current-per-purpose rule holds. A moved
     address re-syncs the flat fields, and `unmerge` restores them exactly.
   - FHIR: a legacy record with only an address and a county keeps its original mapping
     (`text`, `district`). A structured Kenyan postal `line` reads "P.O. Box N" however the
     number was typed.
2. **POA.**
   - Verifying requires the next of kin to hold POA.
   - A malformed attachment id is a 400, not a 500.
   - A new phone number for the same attorney keeps the verification. A different person, or POA
     no longer held, must be verified again.
3. **Next of kin "Other"** must say what the relationship is (screen and server).
4. **Triage v5.**
   - A staff observer is picked from the staff list; a typed name is not enough.
   - Belongings "None" cannot be ticked together with items.
   - The worklist and dashboard rows read "Start" for a triage nobody has begun.
5. **Care plan.**
   - Completing an action completes the urgent medical review and referral tasks the signature
     linked to it (`triage_care_plan.PLAN_COMPLETABLE_FOCUS`). Coded-outcome tasks (the
     psychiatric reviews, legal, allergy review) are still never completed by the plan.
   - A cancelled task is never marked completed, signing a safety plan included.
6. **Safety plan.**
   - A failed save no longer blocks every later save and signing. Its fields are kept, go with
     the next save, and are retried before signing.
   - The printed plan uses the Stanley–Brown headings, includes self-talk and keepsake, and is
     the signed plan only.
7. **Fees.** A returning client brought in from Registration search is charged "Consultation"
   like a first registration (once per facility day). A clinician's re-triage is not.
8. **Facility settings.**
   - The audit entry records the waiting areas and default category before and after.
   - A saved custom area left out of the list is hidden, not deleted, so records keep its name.
9. **Spell check.** Names and identifiers have spell check and autocorrect off: registration,
   triage informant and observer, and staff invitations and edits. Free-text registration boxes
   (allergy details, found location, address of the person who brought the client, guardian
   status) are spell-checked.

**Decided on the owner's instruction "fix all" (2026-12-22):**
10. **Registration writes structured addresses.**
    - The screen sends the `addresses` list: a residential address (Kenya: town and county,
      street optional; international: street, city, country picked from the server's ISO
      3166-1 codes, region / postal code where that country needs them). An optional postal
      address (Kenya: P.O. Box, five-digit postal code, town, county) can be added beside it.
    - "No fixed abode" is an empty list, with that text kept as `Patient.address`.
    - An older record's flat parts are shown as drafts and converted only when the clerk
      changes them, so an unrelated edit never fails on an old address.
    - Country names come from the browser (CLDR) for the server's codes. No name-to-code table
      is kept in code.
    - When editing a client whose next of kin holds POA, the clerk uploads the instrument and it
      is verified in one step. The screen shows who verified it, when, and the document, and
      the verification can be removed.
11. **One residential-address rule** everywhere (`validate_address_list`): a postal address
    needs a residential one beside it, and an empty list means no fixed address. Registration
    asks an identified client for a residential address or "No fixed abode".
12. **One psychiatric review.** The latest entry wins (2026-12-21 over 2026-11-16). When the
    withdrawal review is due and Section N already registered a psychiatric review for the
    triage, signing turns that task into the withdrawal review (`psychiatric_review.adopt`):
    the same task, assignee and history, now needing the coded outcome, with an audit entry.
    No second review is raised or asked to be assigned.

Reversibility: cheap. There are no migrations and no signed record is rewritten. A structured
address made non-current by a flat edit is kept.

### 2026-12-23 — gaps closed against the 2026-12-19 entries; allergies at registration

On the owner's request ("improve, find gaps and fix"). The four 2026-12-19 entries (HIE
connectivity, the HIE call log, roles and permissions, medication orders) were checked against the
code. No migrations.

1. **Allergies at registration.** Registration (a returning client or an edit) no longer clears or
   downgrades an allergy status that triage or a clinician recorded (`_registration_allergy_status`).
   It may still record "none" on a record that knows nothing, and a newly reported allergy, which is
   kept unconfirmed beside the existing ones.
2. **Medication.**
   - **Early doses.** A MISSED dose charted late, or an older round charted after a later one, is a
     second dose inside the gap and needs a reason. Before, only unscheduled doses needed one.
   - **Dispensing by ingredient.** An order naming an ingredient is charged at the tariff of the
     product handed over, and "not charged" names that product.
   - **Discharge.**
     - Malformed lines and an order on two lines are a 400.
     - An amended summary that changes a line to STOP or CHANGE stops the order.
   - **Nursing care page.** The old MAR list is read-only history, with the early-dose reason
     shown. Its Give/Refuse buttons bypassed the timing checks, and Refuse always failed. Doses
     are charted in the MAR panel. `ipd/mar/` refuses a stopped order.
   - **The missed-dose sweep** marks only regular doses of active orders (not PRN, not depot) and
     keeps any note already on the row.
   - **Locking.** Recording a dose locks the order before the dose row, as `administer_order` does,
     so the two routes cannot deadlock.
3. **Roles and teams.**
   - **Unassigned tasks reach a team.** Legal-status tasks with no responsible psychiatrist were
     owned by "Responsible clinician", and discharge planning by "Care team", but neither name
     matched any team (`task_teams.TEAM_ROLE_KEYS`):
     - "Responsible clinician" now reaches psychiatrists;
     - "Care team" reaches psychiatrists, doctors and clinical officers. These are the roles that
       hold the discharge summary and prescribing permissions; nurses hold neither.
     - A test checks that every owner name in the code reaches a role.
     - A group follow-up is assigned to the session's facilitator.
   - **Team notifications.** Unassigned tasks now notify their team
     (`task_notify.team_task_raised`), only staff who can see the record's branch, with the same
     non-clinical card.
   - **Merged roles.** A merged legacy role ("Therapist", "Billing Clerk") resolves to its standard
     role. It is never handed out again or recreated, and a retired role is never returned.
   - **Folded permissions.** An old codename is read as its replacement wherever a permission is
     checked (`catalogue.current_codename`), legal-form signers included.
4. **DHA HIE.**
   - **Write-ahead for claims.** A claim line, document or diagnosis is marked unconfirmed *before*
     it is sent. A worker stopped mid-call therefore never leads to a second send.
     - The mark is cleared only when nothing was sent or SHA refused (4xx).
     - Otherwise the next sync first checks SHA's claim (`/claims/preview`: `claim_attachments[]`,
       `claim_diagnoses[]`), adopts what SHA holds and sends the rest.
     - **VERIFY in UAT:** that the preview's `attachment_type` is the `document_type` we sent. If
       it is not, nothing matches and the document is sent again, as before.
   - **Timeouts.** A repeated sign-in is held to what is left of the retry deadline. A repeated
     write with less than the connect timeout + 5 s left is not sent (`never sent`), rather than
     going out with a 1 s read timeout.
   - **Sign-in failures.** A sign-in 502/504 counts towards the connection guard, and a 503 does
     not. Gateway answers are retried like other calls; refused credentials are not.
   - **Call log.**
     - Test Connection is logged PENDING before it signs in.
     - The log search accepts the reference staff see ("trace …", "(HIE log …)").
     - A call made for a branch is logged under the branch's organisation.
   - **SHR consents.** Resending the consent OTP and refreshing the consent token take the
     consent lock and re-read the consent.
   - **The UAT probe** reads the security-label catalogue fresh, not from the day's cache.

Left for the owner (not built, §7):
- whether every ward order in force must have a discharge line;
- recording the time a late-charted dose was actually given (it is recorded at charting time);
- moving Test Connection and callback registration for all branches into a background job (they
  run in the request, within gunicorn's 120 s);
- whether "Care team" should mean the client's own care team rather than these roles;
- assigned legal-status tasks notifying the responsible psychiatrist.

Reversibility: cheap. There are no migrations and no data is rewritten. The missed-dose sweep marks
fewer rows from now on.

### 2026-12-28 — medical review: its own signed form, and the work it closes and raises

On the owner's confirmation of 2026-12-28 (mapping stated before building, §7):

1. **Medical review is physical health only** (`care_pathway/medical_review.py`). Its form replaces
   the generic delivery form and its four mixed options: reason, symptoms and examination, whether a
   physical cause is likely, outcome, re-review date and time, and plan. Reason, physical cause and
   outcome are served value sets (`medical-review-reason`, `medical-review-physical-cause`,
   `medical-review-outcome`; migration `care_pathway 0089_medical_review_form`).
2. **Only a prescriber signs one** (`clinical.medication.prescribe`), as the care plan already
   required. Other clinical staff read the summary.
3. **One store.** A review is an `InterventionRecord`, so history, billing and correction are
   unchanged. A repeated request is recorded once. It needs an open episode.
4. **Signing does the linked work.** Every outcome completes the client's open medical review tasks,
   including the one raised by the triage signature.
   - Fit for care here completes the care-plan action, unless the plan has further reviews to deliver.
   - Treat and re-review keeps the action open and raises a dated task that only the next signed
     review completes.
   - Transfer keeps the action open and raises an urgent transfer on the plan's referral action.
5. **Correcting** a review reopens the tasks and the action it closed, unless a later review stands.
   A re-review or transfer task it raised stays open for its owner, and so do the tasks, orders and
   observation level its plan raised.
6. **The summary** opens one table at a time: diagnoses, validated laboratory results (those not acknowledged
   first), tests awaited, and current medicines only (active or on hold).

7. **The plan is actions, not a text box** (`care_pathway/medical_review_plan.py`). The prescriber
   chooses what happens next and signing raises each action where it is done, in one transaction:
   laboratory tests, repeat vital signs, observation level, psychiatric review, nursing instruction,
   or an action in their own words, plus an optional note. Medicines are placed in the prescribing
   screen, which makes the safety checks, and not by the signature.
   - A task names one person. Nursing work goes to a named nurse of the branch; a written action goes
     to any of its clinical staff.
   - Repeat vital signs complete when vital signs are recorded at or after the due time.
   - One action is written at a time and then becomes one line in the plan. Nursing actions are not
     offered at a branch with no nurse.
   - The opened review shows how each action stands now.
8. **Short lists are one-tap choices**, not dropdowns. The history lists only what identifies a
   review; opening it shows the full record.

FHIR R4 (not emitted yet): `Procedure` (`reasonCode`, `outcome`) with a `ClinicalImpression`
(`description`, `finding`, `summary`, `note`); the re-review, transfer and
plan tasks are `Task`; laboratory tests are `ServiceRequest`. VERIFY: SNOMED
CT codes for the three value sets before any are emitted. Outstanding from §3: profiles, validator
run and published examples.

Reversibility: cheap. The migration adds one column and widens `next_action` to text.

### 2026-12-28 (cont.) — one style for every clinical module

On the owner's instruction, the medical review's style applies to every module opened in
Interventions (`InterventionDrawer.tsx`):

- square edges on every box; a plain text heading without badges or an icon; tools as headed
  sections, not cards inside the card;
- a short clinical list is a one-tap choice (`modules/Choices.tsx`). Lists of people, long lists and
  the "not measured" reasons beside each vital sign stay as drop-downs;
- the clinical context opens on request; the banner keeps the allergies and alerts in view.

Presentation only: no field, check, permission or stored value changed.
