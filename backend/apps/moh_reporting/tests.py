"""MOH reporting (guide.md 2026-12-04): what counts as an outpatient visit,
new / revisit, the MOH 204 and 240 registers, the MOH 705A / 705B snapshots and
their life cycle, who may open them, the audit trail and the FHIR MeasureReport."""

import io
import json
from pathlib import Path

from django.test import SimpleTestCase
from django.urls import reverse

from apps.accounts.models import Role
from apps.clinical_encounter.models import DiagnosisCode, Encounter
from apps.dha_interop.fhir_validation.validator import validate_bundle
from apps.dha_interop.models import LoincCodeIndex
from apps.lims.models import LabOrder, LabResult, LabSpecimen
from apps.mhp_program.test_nacada import NacadaTestCase, _at
from apps.sysadmin_audit.models import AuditLogEntry
from apps.tenancy.context import platform_admin_context

from .models import MohSummaryReport

MONTH = "2026-10"


class MohTestCase(NacadaTestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            officer = Role.objects.get(system_key="records_officer", organization__isnull=True)
            self.officer = self._user(
                "records@cafric.test", [(officer, self.thika)], "Rose", "Wanjiru"
            )

    def contact(self, patient, day=6, hour=10, kind="TRIAGE", branch=None, **extra):
        with platform_admin_context():
            encounter = Encounter.objects.create(
                organization=self.org,
                patient=patient,
                branch=branch or self.thika,
                encounter_type=kind,
                **extra,
            )
            Encounter.objects.filter(pk=encounter.pk).update(opened_at=_at(day, hour))
            encounter.refresh_from_db()
        return encounter

    def diagnose(self, encounter, code="6A70.1", **extra):
        with platform_admin_context():
            return DiagnosisCode.objects.create(
                organization=self.org,
                encounter=encounter,
                icd11_code_id=code,
                verification_status=extra.pop("verification_status", "CONFIRMED"),
                **extra,
            )

    def get(self, name, user=None, **params):
        user = user or self.officer
        return self.client.get(
            reverse(name), {"month": MONTH, **params}, **self.auth(user, self.thika)
        )

    def register(self, group="B", **params):
        response = self.get("moh-register-204", group=group, **params)
        self.assertEqual(response.status_code, 200, getattr(response, "data", None))
        return response.data["rows"]

    def compile(self, code="MOH705B", user=None, **extra):
        return self.client.post(
            reverse("moh-summary-list"),
            {"report_code": code, "month": MONTH, **extra},
            format="json",
            **self.auth(user or self.officer, self.thika),
        )

    def post(self, name, pk, body=None, user=None):
        return self.client.post(
            reverse(name, args=[pk]),
            body or {},
            format="json",
            **self.auth(user or self.officer, self.thika),
        )


class VisitTests(MohTestCase):
    def test_contacts_on_one_day_are_one_visit_and_ward_rounds_are_not_counted(self):
        with platform_admin_context():
            adult = self.patient()
            admitted = self.patient(last="Kamau")
            child = self.patient(dob="2023-01-20", last="Otieno")
            ageless = self.patient(dob=None, last="Njeri")
        self.contact(adult, kind="TRIAGE", hour=8)
        self.contact(adult, kind="PSYCHIATRY", hour=11)  # same day → same visit
        self.contact(adult, day=20, kind="OUTPATIENT")  # another day → a second visit
        self.contact(adult, day=21, status="ENTERED_IN_ERROR")
        self.contact(adult, day=22, branch=self.ruiru)  # another branch
        # Admitted on the 6th: the triage before it counts, the round after it doesn't.
        self.contact(admitted, day=6, hour=9)
        with platform_admin_context():
            self.admit(self.episode(admitted), day=6)
        self.contact(admitted, day=8, kind="PSYCHIATRY")
        self.contact(admitted, day=9, kind="INPATIENT")
        self.contact(child)
        self.contact(ageless)

        adults = self.register("B")
        self.assertEqual(
            [(r["client_name"], r["date"]) for r in adults],
            [
                ("Faith Mwangi", "2026-10-06"),
                ("Faith Kamau", "2026-10-06"),
                ("Faith Mwangi", "2026-10-20"),
            ],
        )
        self.assertEqual(adults[0]["contacts"], ["Psychiatry review", "Triage"])
        self.assertIsNone(adults[0]["previous_visit"])
        self.assertEqual(adults[2]["previous_visit"], "2026-10-06")
        under_five = self.register("A")
        self.assertEqual([r["client_name"] for r in under_five], ["Faith Otieno"])
        self.assertEqual(under_five[0]["age"], "3 y 8 m")
        self.assertEqual([r["client_name"] for r in self.register("unknown")], ["Faith Njeri"])

    def test_an_estimated_age_places_the_visit_and_says_so(self):
        with platform_admin_context():
            client = self.patient(dob=None)
            client.estimated_age = 40
            client.save()
        self.contact(client)
        self.assertEqual(self.register("B")[0]["age"], "40 y (estimated)")


class AttendanceTests(MohTestCase):
    def test_new_or_revisit_is_recorded_once_per_visit_on_its_first_contact(self):
        with platform_admin_context():
            client = self.patient()
        first = self.contact(client, hour=8)
        second = self.contact(client, hour=12, kind="INTAKE")
        self.assertEqual(self.register()[0]["attendance"], "")
        url = reverse("moh-attendance")
        body = {"patient": str(client.id), "date": "2026-10-06", "attendance": "NEW"}
        response = self.client.post(url, body, format="json", **self.auth(self.officer, self.thika))
        self.assertEqual(response.status_code, 200, response.data)
        with platform_admin_context():
            first.refresh_from_db()
            second.refresh_from_db()
        self.assertEqual((first.moh_attendance, second.moh_attendance), ("NEW", ""))
        self.assertEqual(first.moh_attendance_recorded_by_id, self.officer.id)
        self.assertEqual(self.register()[0]["attendance_label"], "New")

    def test_a_day_with_no_outpatient_visit_is_refused(self):
        with platform_admin_context():
            client = self.patient()
        body = {"patient": str(client.id), "date": "2026-10-06", "attendance": "NEW"}
        response = self.client.post(
            reverse("moh-attendance"), body, format="json", **self.auth(self.officer, self.thika)
        )
        self.assertEqual(response.status_code, 400)


class SummaryTests(MohTestCase):
    def test_705b_counts_visits_attendance_and_icd11_codes_exactly(self):
        for last in ("A", "B", "C"):
            with platform_admin_context():
                client = self.patient(last=last)
            visit = self.contact(client)
            self.diagnose(visit, "6A70.1")
            self.diagnose(visit, "6A70.1")  # twice in one visit: once
        with platform_admin_context():
            flagged = self.patient(last="D")
        self.diagnose(self.contact(flagged), "6C40.20", code_review_reason="stub code")
        with platform_admin_context():
            ruled_out = self.patient(last="E")
        self.diagnose(self.contact(ruled_out), "6A70.1", verification_status="RULED_OUT")
        with platform_admin_context():
            child = self.patient(dob="2024-02-01", last="F")
        self.contact(child)  # 705A, not 705B

        response = self.compile()
        self.assertEqual(response.status_code, 201, response.data)
        sections = {s["code"]: s for s in response.data["summary_data"]["sections"]}
        self.assertEqual(sections["attendances"]["total"]["display"], "5")
        attendance = {
            r["code"]: r["value"] for r in sections["attendances"]["breakdowns"][0]["rows"]
        }
        self.assertEqual(attendance, {"NEW": 0, "REVISIT": 0, "not-recorded": 5})
        dx = {r["code"]: r for r in sections["diagnoses"]["breakdowns"][0]["rows"]}
        self.assertEqual(sections["diagnoses"]["total"]["value"], 4)
        self.assertEqual(dx["6A70.1"]["value"], 3)  # exact, no "<5"
        self.assertEqual(dx["under-review"]["value"], 1)
        self.assertNotIn("6C40.20", dx)
        self.assertEqual(dx["none"]["value"], 1)
        self.assertEqual(response.data["status"], "DRAFT")

    def test_validate_submit_then_amend_with_a_reason(self):
        report = self.compile().data
        self.assertEqual(
            self.post(
                "moh-summary-submit", report["id"], {"submitted_on": "2026-11-10"}
            ).status_code,
            400,  # not validated yet
        )
        self.assertEqual(self.post("moh-summary-validate", report["id"]).status_code, 200)
        early = self.post("moh-summary-submit", report["id"], {"submitted_on": "2026-10-20"})
        self.assertEqual(early.status_code, 400)
        submitted = self.post(
            "moh-summary-submit",
            report["id"],
            {"submitted_on": "2026-11-10", "submission_note": "Entered by HRIO"},
        )
        self.assertEqual(submitted.status_code, 200, submitted.data)
        self.assertEqual(submitted.data["status"], "SUBMITTED")

        self.assertEqual(self.compile().status_code, 400)  # amendment needs a reason
        amended = self.compile(amendment_reason="Late diagnosis corrected")
        self.assertEqual(amended.status_code, 201)
        self.assertEqual(str(amended.data["supersedes"]), str(report["id"]))
        with platform_admin_context():
            old = MohSummaryReport.objects.get(pk=report["id"])
        self.assertEqual(old.status, "SUBMITTED")  # the submitted figures are kept
        self.assertEqual(self.post("moh-summary-validate", report["id"]).status_code, 400)

    def test_a_later_correction_shows_as_differing_from_the_records(self):
        with platform_admin_context():
            client = self.patient()
        self.contact(client)
        report = self.compile().data
        detail = self.client.get(
            reverse("moh-summary-detail", args=[report["id"]]),
            **self.auth(self.officer, self.thika),
        )
        self.assertFalse(detail.data["differs_from_records"])
        self.client.post(
            reverse("moh-attendance"),
            {"patient": str(client.id), "date": "2026-10-06", "attendance": "REVISIT"},
            format="json",
            **self.auth(self.officer, self.thika),
        )
        detail = self.client.get(
            reverse("moh-summary-detail", args=[report["id"]]),
            **self.auth(self.officer, self.thika),
        )
        self.assertTrue(detail.data["differs_from_records"])

    def test_a_month_that_has_not_ended_is_refused(self):
        self.assertEqual(self.compile(month="2099-01").status_code, 400)
        self.assertEqual(self.compile(month="October").status_code, 400)

    def test_print_and_spreadsheet_are_audited(self):
        report = self.compile().data
        url = reverse("moh-summary-print-report", args=[report["id"]])
        auth = self.auth(self.officer, self.thika)
        self.assertIn("MOH 705B", self.client.get(url, **auth).content.decode())
        book = self.client.get(url, {"output": "xlsx"}, **auth)
        from openpyxl import load_workbook

        self.assertEqual(load_workbook(io.BytesIO(book.content)).sheetnames, ["About", "Figures"])
        with platform_admin_context():
            outputs = [
                d.get("output") or d["action"]
                for d in AuditLogEntry.objects.filter(
                    model="moh_reporting.mohsummaryreport", field_diff__has_key="action"
                )
                .order_by("timestamp")
                .values_list("field_diff", flat=True)
            ]
        self.assertEqual(outputs, ["compiled", "preview", "Excel download"])


class LabRegisterTests(MohTestCase):
    def test_lab_orders_with_samples_and_the_result_in_force(self):
        with platform_admin_context():
            client = self.patient()
            encounter = self.contact(client)
            test = LoincCodeIndex.objects.first()
            order = LabOrder.objects.create(
                organization=self.org, encounter=encounter, loinc_code=test, priority="urgent"
            )
            LabOrder.objects.filter(pk=order.pk).update(ordered_at=_at(6, 11))
            bad = LabSpecimen.objects.create(
                organization=self.org, lab_order=order, rejected_reason="RH"
            )
            LabSpecimen.objects.filter(pk=bad.pk).update(collected_at=_at(6, 11))
            good = LabSpecimen.objects.create(organization=self.org, lab_order=order)
            LabSpecimen.objects.filter(pk=good.pk).update(collected_at=_at(6, 12))
            first = LabResult.objects.create(
                organization=self.org,
                lab_order=order,
                specimen=good,
                result_value="5.1",
                unit="mmol/L",
                is_validated=True,
                validated_at=_at(6, 14),
            )
            LabResult.objects.create(
                organization=self.org,
                lab_order=order,
                specimen=good,
                result_value="5.4",
                unit="mmol/L",
                supersedes=first,
                correction_reason="transcription",
            )  # not yet validated: the first stays in force
            self.assertTrue(bad.rejected_reason)
        response = self.get("moh-register-240")
        self.assertEqual(response.status_code, 200, response.data)
        row = response.data["rows"][0]
        self.assertEqual(row["result"], "5.1 mmol/L")
        self.assertEqual(row["samples_rejected"], ["Hemolysis"])
        self.assertEqual(row["turnaround_hours"], 2.0)
        self.assertEqual(row["priority"], "Urgent")


class AccessAndAuditTests(MohTestCase):
    def test_only_records_officers_and_org_admin_open_moh_reports(self):
        self.assertEqual(self.get("moh-register-204", user=self.nurse).status_code, 403)
        self.assertEqual(self.compile(user=self.nurse).status_code, 403)
        self.assertEqual(self.get("moh-register-204", user=self.admin).status_code, 200)
        self.assertEqual(self.get("moh-settings").status_code, 200)

    def test_another_branch_is_refused(self):
        response = self.client.get(
            reverse("moh-register-204"),
            {"month": MONTH, "branch": str(self.ruiru.id)},
            **self.auth(self.officer, self.thika),
        )
        self.assertEqual(response.status_code, 400)

    def test_register_reads_are_views_and_a_pdf_is_an_export(self):
        with platform_admin_context():
            client = self.patient()
        self.contact(client)
        self.get("moh-register-204")
        preview = self.get("moh-register-204-print")
        self.assertIn("Faith Mwangi", preview.content.decode())
        with platform_admin_context():
            entries = list(
                AuditLogEntry.objects.filter(model="moh_reporting.register204")
                .order_by("timestamp")
                .values_list("action", "field_diff")
            )
        self.assertEqual(
            [(a, d["output"], d["rows"]) for a, d in entries],
            [("VIEW", "screen", 1), ("VIEW", "preview", 1)],
        )

    def test_no_spreadsheet_of_a_patient_level_register(self):
        response = self.get("moh-register-204-print", output="xlsx")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("text/html"))


class BranchMetadataTests(MohTestCase):
    def test_khis_uid_must_look_like_a_dhis2_uid(self):
        url = reverse("branch-detail", args=[self.thika.id])
        auth = self.auth(self.admin, self.thika)
        bad = self.client.patch(url, {"khis_org_unit_uid": "12345"}, format="json", **auth)
        self.assertEqual(bad.status_code, 400)
        good = self.client.patch(
            url,
            {"khis_org_unit_uid": "ThikaCentre", "admin_ward": "Township"},
            format="json",
            **auth,
        )
        self.assertEqual(good.status_code, 200, good.data)
        missing = self.get("moh-settings", user=self.admin).data["branches"]
        thika = next(b for b in missing if b["branch_name"] == "Thika")
        self.assertNotIn("KHIS organisation unit UID", thika["missing"])
        self.assertIn("MFL code", thika["missing"])


class FhirR4ConformanceMohTests(MohTestCase):
    def test_a_stored_705_is_a_valid_r4_measure_report(self):
        with platform_admin_context():
            client = self.patient()
        self.diagnose(self.contact(client))
        report = self.compile().data
        response = self.client.get(
            reverse("moh-summary-fhir-bundle", args=[report["id"]]),
            **self.auth(self.officer, self.thika),
        )
        self.assertEqual(response.status_code, 200)
        bundle = response.json()
        self.assertEqual(validate_bundle(bundle), {})
        measure = bundle["entry"][0]["resource"]
        self.assertTrue(measure["measure"].startswith("urn:citramac:measure:moh-705:MOH705B:"))
        counts = [
            s["population"][0]
            for g in measure["group"]
            for st in g.get("stratifier", [])
            for s in st["stratum"]
        ]
        self.assertTrue(all("count" in c for c in counts))  # exact: nothing masked


class FhirR4ConformanceMohExamplesTests(SimpleTestCase):
    """Published examples (guide.md §3 item 8): a routine month, an edge case
    (an amendment with an ICD-11 code under review), and an omission (no visits)."""

    EXAMPLES = Path(__file__).parent / "fhir_examples"

    def test_there_are_at_least_three_valid_examples(self):
        paths = sorted(self.EXAMPLES.glob("moh-705-*.json"))
        self.assertGreaterEqual(len(paths), 3)
        for path in paths:
            with self.subTest(example=path.name):
                bundle = json.loads(path.read_text())
                self.assertEqual(validate_bundle(bundle), {})
                self.assertEqual(
                    [e["resource"]["resourceType"] for e in bundle["entry"]],
                    ["MeasureReport", "Provenance"],
                )

    def test_omission_example_reports_zeros(self):
        bundle = json.loads((self.EXAMPLES / "moh-705-omission-no-visits.json").read_text())
        report = bundle["entry"][0]["resource"]
        self.assertEqual([g["population"][0]["count"] for g in report["group"]], [0, 0, 0])
