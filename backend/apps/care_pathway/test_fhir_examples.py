"""Published discharge-summary and triage examples (guide.md §3 item 8).

Every example under `fhir_examples/` must stay valid against HL7's R4 4.0.1
base schema. The class name starts with `FhirR4Conformance` so the CI step that
selects `-k FhirR4Conformance` runs it on every build.
"""

import json
from pathlib import Path

from django.test import SimpleTestCase

from apps.dha_interop.fhir_validation import kenya_core
from apps.dha_interop.fhir_validation.validator import validate_bundle, validate_resource

EXAMPLES = Path(__file__).parent / "fhir_examples"
IPD_EXAMPLES = Path(__file__).parent.parent / "ipd_ward" / "fhir_examples"


def _load(name):
    return json.loads((EXAMPLES / f"{name}.json").read_text())


def _types(bundle):
    return [entry["resource"]["resourceType"] for entry in bundle["entry"]]


class FhirR4ConformanceDischargeExamplesTests(SimpleTestCase):
    def test_there_are_at_least_three_examples(self):
        self.assertGreaterEqual(len(list(EXAMPLES.glob("discharge-*.json"))), 3)

    def test_every_example_is_a_valid_r4_document_bundle(self):
        for path in sorted(EXAMPLES.glob("discharge-*.json")):
            with self.subTest(example=path.name):
                bundle = json.loads(path.read_text())
                self.assertEqual(validate_bundle(bundle), {})
                self.assertEqual(bundle["type"], "document")
                self.assertEqual(_types(bundle)[0], "Composition")
                composition = bundle["entry"][0]["resource"]
                # Who, when and on whose authority (guide.md §3 item 4).
                self.assertTrue(composition["author"])
                self.assertEqual(composition["attester"][0]["mode"], "legal")
                provenance = bundle["entry"][-1]["resource"]
                self.assertEqual(provenance["resourceType"], "Provenance")
                self.assertTrue(provenance["agent"][0]["role"][0]["text"])

    def test_routine_example_has_a_coded_diagnosis_and_a_live_medicine(self):
        bundle = _load("discharge-routine-home")
        self.assertIn("Condition", _types(bundle))
        medicines = [
            e["resource"]
            for e in bundle["entry"]
            if e["resource"]["resourceType"] == "MedicationRequest"
        ]
        self.assertEqual([m["status"] for m in medicines], ["active"])

    def test_edge_example_records_legal_status_and_a_stopped_medicine(self):
        bundle = _load("discharge-edge-involuntary-ama")
        composition = bundle["entry"][0]["resource"]
        self.assertIn("Legal status at discharge", [s["title"] for s in composition["section"]])
        medicines = [
            e["resource"]
            for e in bundle["entry"]
            if e["resource"]["resourceType"] == "MedicationRequest"
        ]
        self.assertEqual([m["status"] for m in medicines], ["stopped"])
        encounter = next(
            e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Encounter"
        )
        self.assertEqual(
            encounter["hospitalization"]["dischargeDisposition"]["coding"][0]["code"], "AMA"
        )
        # The client refused to sign the against-advice acknowledgement: the
        # refusal is an agent with the reason, the witness's is the only signature.
        [ack] = [
            e["resource"]
            for e in bundle["entry"]
            if e["resource"]["resourceType"] == "Provenance"
            and e["resource"]["id"].startswith("ama-")
        ]
        encounter_url = next(
            e["fullUrl"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Encounter"
        )
        self.assertEqual(ack["target"][0]["reference"], encounter_url)
        self.assertTrue(ack["agent"][0]["role"][0]["text"].startswith("Refused to sign: "))
        self.assertEqual([s["type"][0]["code"] for s in ack["signature"]], ["witness"])
        self.assertEqual(ack["signature"][0]["sigFormat"], "image/png")

    def test_amendment_example_replaces_the_earlier_version(self):
        composition = _load("discharge-amendment-v2")["entry"][0]["resource"]
        self.assertEqual(composition["status"], "amended")
        self.assertEqual(composition["relatesTo"][0]["code"], "replaces")

    def test_omission_example_leaves_out_what_was_not_recorded(self):
        bundle = _load("discharge-omission-no-diagnosis-or-medication")
        self.assertNotIn("Condition", _types(bundle))
        self.assertNotIn("MedicationRequest", _types(bundle))
        titles = [s["title"] for s in bundle["entry"][0]["resource"]["section"]]
        self.assertNotIn("Diagnoses", titles)
        self.assertNotIn("Discharge medications", titles)


class FhirR4ConformanceTriageExamplesTests(SimpleTestCase):
    """Triage bundles: routine (GREEN), edge (RED with a suicide-risk alert and a
    safety-plan task), edge (critical vitals → medical escalation, with the
    referral received and a referral out), telephone / third-party (findings
    sourced to the caller) and omission (unidentified, not yet triaged — nothing is sent for an
    assessment that never happened)."""

    def test_every_example_is_valid_r4_and_there_are_at_least_three(self):
        paths = sorted(EXAMPLES.glob("triage-*.json"))
        self.assertGreaterEqual(len(paths), 3)
        for path in paths:
            with self.subTest(example=path.name):
                bundle = json.loads(path.read_text())
                self.assertEqual(validate_bundle(bundle), {})
                encounter = next(
                    e["resource"]
                    for e in bundle["entry"]
                    if e["resource"]["resourceType"] == "Encounter"
                )
                # Every encounter hangs off the episode (guide.md §4).
                self.assertTrue(encounter["episodeOfCare"])

    def test_signed_triage_carries_its_provenance(self):
        types = _types(_load("triage-routine-green"))
        self.assertIn("QuestionnaireResponse", types)
        self.assertIn("Provenance", types)

    def test_edge_example_raises_a_flag_and_a_task(self):
        types = _types(_load("triage-edge-red-suicide-risk"))
        self.assertIn("Flag", types)
        self.assertIn("Task", types)

    def test_findings_are_observations_with_their_source(self):
        # Triage v5: one Observation per shared clinical finding, derived from the
        # QuestionnaireResponse and covered by the signature's Provenance.
        bundle = _load("triage-routine-green")
        observations = [
            r
            for r in (e["resource"] for e in bundle["entry"])
            if r["resourceType"] == "Observation"
        ]
        self.assertTrue(observations)
        for obs in observations:
            self.assertTrue(obs["derivedFrom"] and obs["encounter"] and obs["performer"])
        phone = _load("triage-telephone-third-party")
        reported = next(
            r
            for r in (e["resource"] for e in phone["entry"])
            if r["resourceType"] == "Observation"
            and r["code"]["coding"][0]["code"] == "SUICIDE_SELF_HARM"
        )
        self.assertIn("Third-party report", reported["performer"][0]["display"])

    def test_medical_escalation_example_records_both_referrals(self):
        # Rules 2026-10-28.2: a critical measurement is an acute medical concern; the
        # referral received (ServiceRequest + its note) and the referral out.
        bundle = _load("triage-edge-medical-escalation-referral")
        resources = [e["resource"] for e in bundle["entry"]]
        flags = {r["code"]["coding"][0]["code"] for r in resources if r["resourceType"] == "Flag"}
        self.assertTrue({"MEDICAL_CONCERN", "ABNORMAL_VITALS"} <= flags)
        requests = [r for r in resources if r["resourceType"] == "ServiceRequest"]
        self.assertEqual(len(requests), 2)
        note = next(r for r in resources if r["resourceType"] == "DocumentReference")
        self.assertTrue(note["author"] and note["content"][0]["attachment"]["data"])
        provenance = next(r for r in resources if r["resourceType"] == "Provenance")
        targets = {t["reference"] for t in provenance["target"]}
        for entry in bundle["entry"]:
            if entry["resource"]["resourceType"] in ("ServiceRequest", "DocumentReference"):
                self.assertIn(entry["fullUrl"], targets)

    def test_omission_example_sends_no_assessment(self):
        bundle = _load("triage-omission-unidentified-not-yet-triaged")
        self.assertEqual(_types(bundle), ["Patient", "EpisodeOfCare", "Encounter"])
        self.assertEqual(bundle["entry"][0]["resource"]["name"][0]["use"], "temp")


class FhirR4ConformancePsychiatricReviewExamplesTests(SimpleTestCase):
    """The psychiatric review on withdrawal (rules 2026-10-29.1): requested
    (routine), completed — withdrawal not confirmed (edge), and not reviewed
    because the client left (omission). A completed review carries its coded
    outcome and the Provenance of who recorded it."""

    def test_every_example_is_valid_r4_and_hangs_off_the_episode(self):
        paths = sorted(EXAMPLES.glob("psychiatric-review-*.json"))
        self.assertGreaterEqual(len(paths), 3)
        for path in paths:
            with self.subTest(example=path.name):
                bundle = json.loads(path.read_text())
                self.assertEqual(validate_bundle(bundle), {})
                resources = [e["resource"] for e in bundle["entry"]]
                encounter = next(r for r in resources if r["resourceType"] == "Encounter")
                self.assertTrue(encounter["episodeOfCare"])
                task = next(r for r in resources if r["resourceType"] == "Task")
                self.assertEqual(task["code"]["coding"][0]["code"], "psychiatric_review_withdrawal")
                self.assertIn(task["priority"], ("urgent", "routine"))

    def test_a_completed_review_has_an_outcome_and_its_provenance(self):
        for name, outcome in (
            ("psychiatric-review-edge-benzodiazepine-not-confirmed", "withdrawal_not_confirmed"),
            ("psychiatric-review-omission-client-left-not-reviewed", "not_reviewed"),
        ):
            with self.subTest(example=name):
                bundle = _load(name)
                task_entry = next(
                    e for e in bundle["entry"] if e["resource"]["resourceType"] == "Task"
                )
                task = task_entry["resource"]
                self.assertEqual(task["status"], "completed")
                coded = task["output"][0]["valueCodeableConcept"]["coding"][0]["code"]
                self.assertEqual(coded, outcome)
                targets = [
                    t["reference"]
                    for e in bundle["entry"]
                    if e["resource"]["resourceType"] == "Provenance"
                    for t in e["resource"]["target"]
                ]
                self.assertIn(task_entry["fullUrl"], targets)

    def test_a_requested_review_has_no_outcome_yet(self):
        bundle = _load("psychiatric-review-routine-opioid-withdrawal-requested")
        task = next(
            e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Task"
        )
        self.assertEqual(task["status"], "requested")
        self.assertNotIn("output", task)


class FhirR4ConformanceNursingPsychiatricReviewTaskExamplesTests(SimpleTestCase):
    """Nurse-requested review Tasks use Kenya Core, carry their SBAR only within
    the facility, and show request, in-progress, and client-left outcomes."""

    def test_examples_are_r4_tasks_conformant_to_the_kenya_core_profile(self):
        paths = sorted(IPD_EXAMPLES.glob("psychiatric-review-request-*.json"))
        self.assertGreaterEqual(len(paths), 3)
        for path in paths:
            with self.subTest(example=path.name):
                task = json.loads(path.read_text())
                self.assertEqual(validate_resource(task), [])
                self.assertEqual(task["resourceType"], "Task")
                self.assertEqual(
                    task["meta"]["profile"],
                    ["https://fhir.dha.go.ke/core/StructureDefinition/kenya-core-task"],
                )
                self.assertTrue(task["for"] and task["encounter"] and task["requester"])
                self.assertTrue(task["authoredOn"] and task["description"])
                self.assertEqual(task["code"]["coding"][0]["code"], "fulfill")
        statuses = {json.loads(path.read_text())["status"] for path in paths}
        self.assertEqual(statuses, {"requested", "in-progress", "completed"})

    def test_client_left_example_carries_the_served_not_reviewed_outcome(self):
        task = json.loads(
            (IPD_EXAMPLES / "psychiatric-review-request-not-reviewed.json").read_text()
        )
        self.assertEqual(
            task["output"][0]["valueCodeableConcept"]["coding"][0]["code"], "not_reviewed"
        )


class FhirR4ConformanceIntakeRiskTaskExamplesTests(SimpleTestCase):
    """Signed intake follow-ups are Kenya Core Tasks on the intake encounter."""

    def test_examples_are_r4_tasks_conformant_to_the_kenya_core_profile(self):
        paths = sorted(EXAMPLES.glob("intake-risk-task-*.json"))
        self.assertGreaterEqual(len(paths), 3)
        profile = kenya_core.profile_url("kenya-core-task")
        for path in paths:
            with self.subTest(example=path.name):
                task = json.loads(path.read_text())
                self.assertEqual(validate_resource(task), [])
                self.assertEqual(task["resourceType"], "Task")
                self.assertEqual(task["meta"]["profile"], [profile])
                self.assertTrue(task["for"] and task["encounter"] and task["requester"])
                self.assertTrue(task["owner"] and task["authoredOn"])
                self.assertEqual(task["code"]["coding"][0]["code"], "fulfill")
                self.assertEqual(kenya_core.check(task, profile), [])

    def test_examples_cover_requested_urgent_and_completed_work(self):
        statuses = {
            json.loads(path.read_text())["status"]
            for path in EXAMPLES.glob("intake-risk-task-*.json")
        }
        self.assertEqual(statuses, {"requested", "completed"})
        urgent = json.loads((EXAMPLES / "intake-risk-task-edge-urgent-review.json").read_text())
        self.assertEqual(urgent["priority"], "urgent")
