"""LOINC module and local → Kenya Core maps (guide.md 2026-12-02)."""

import json
from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase, TestCase

from apps.client_registry.models import AllergyRecord
from apps.pharmacy.tests import PharmacyFixture
from apps.tenancy.context import platform_admin_context

from .fhir_mapper import build_medication_request_resource
from .fhir_validation import kenya_core
from .fhir_validation.validator import validate_bundle, validate_resource
from .models import NationalDrugIndex
from .terminology import kenya_core_maps as maps
from .terminology import loinc

ROUTES_CS = "https://fhir.dha.go.ke/terminology/CodeSystem/route-of-administration-cs"
EXAMPLES = Path(__file__).resolve().parent / "fhir_examples"


class LoincModuleTests(SimpleTestCase):
    def test_every_code_is_well_formed_with_its_check_digit(self):
        self.assertGreater(len(loinc.ALL), 40)
        for entry in loinc.ALL:
            self.assertTrue(loinc.is_well_formed(entry.code), entry.code)
            self.assertTrue(entry.display.strip(), entry.code)
            self.assertEqual(entry.coding()["system"], "http://loinc.org")

    def test_check_digit_rejects_a_typo(self):
        self.assertTrue(loinc.is_well_formed("8867-4"))
        self.assertFalse(loinc.is_well_formed("8867-5"))
        self.assertFalse(loinc.is_well_formed("08867-4"))

    def test_codes_are_unique_and_unconfirmed_ones_are_never_offered(self):
        codes = [entry.code for entry in loinc.ALL]
        self.assertEqual(len(codes), len(set(codes)))
        for code in [*loinc.UNCONFIRMED_LAB_INDEX, *loinc.DO_NOT_USE]:
            self.assertIsNone(loinc.get(code), code)

    def test_lab_index_entries_are_module_entries(self):
        for entry in loinc.LAB_INDEX:
            self.assertIs(loinc.get(entry.code), entry)


class KenyaCoreMapTests(SimpleTestCase):
    def test_every_mapped_display_is_exactly_one_package_concept(self):
        for cs_id, mapping in (
            (maps.ROUTE_CODESYSTEM, maps.ROUTE_TO_KENYA_CORE),
            (maps.REGULATOR_CODESYSTEM, maps.REGULATOR_TO_KENYA_CORE),
            (maps.MANIFESTATION_CODESYSTEM, maps.SEVERITY_TO_MANIFESTATION),
        ):
            url, _version, concepts = kenya_core.codesystem(cs_id)
            for key, display in mapping.items():
                coding = kenya_core.codesystem_coding_by_display(cs_id, display)
                self.assertEqual(coding["system"], url, key)
                self.assertIn((coding["code"], display), concepts, key)

    def test_a_display_not_in_the_package_fails_loudly(self):
        with self.assertRaises(KeyError):
            kenya_core.codesystem_coding_by_display(maps.ROUTE_CODESYSTEM, "By telepathy")

    def test_unmapped_values_stay_local(self):
        self.assertIsNone(maps.regulator_coding("NACADA"))
        self.assertIsNone(maps.regulator_coding("OTHER"))
        self.assertIsNone(maps.licensing_body_extension("NACADA"))
        self.assertIsNone(maps.manifestation_coding("SEVERE"))
        self.assertIsNone(maps.route_coding("NASAL"))

    def test_licensing_body_extension_url_comes_from_the_package(self):
        ext = maps.licensing_body_extension("NCK")
        self.assertEqual(ext["url"], kenya_core.profile_url("licensing-body-extension"))
        self.assertEqual(
            ext["valueCodeableConcept"]["coding"][0]["display"], "Nursing Council of Kenya (NCK)"
        )


class DosageRouteTests(TestCase):
    def test_route_text_is_coded_beside_the_local_code(self):
        for text in ("Intramuscular (IM)", "IM", "intramuscular (im)"):
            route = maps.dosage_route(text)
            self.assertEqual(route["text"], text)
            kenya, local = route["coding"]
            self.assertEqual((kenya["system"], kenya["display"]), (ROUTES_CS, "Intramuscular"))
            self.assertEqual((local["system"], local["code"]), (maps.ROUTE_LOCAL_SYSTEM, "IM"))

    def test_unknown_or_blank_route_text_is_not_coded(self):
        self.assertIsNone(maps.dosage_route("by mouth with food"))
        self.assertIsNone(maps.dosage_route(""))

    def test_medication_request_carries_the_route_and_stays_valid_r4(self):
        item = SimpleNamespace(
            id="7b0d5c1e-3f7a-4c8e-9a51-2d6f0b9e4a11",
            drug=NationalDrugIndex.objects.get(pk="GE10410"),
            dose="20 mg",
            route="Oral",
            frequency="Once daily",
            duration="28 days",
            status="active",
            status_reason_code="",
            status_reason_text="",
            dispense_quantity=None,
            prescription=SimpleNamespace(prescribed_at=None),
        )
        resource = build_medication_request_resource(item, "urn:uuid:patient")
        payload = json.loads(resource.json())
        validate_resource(payload)
        coding = payload["dosageInstruction"][0]["route"]["coding"]
        self.assertEqual([c["system"] for c in coding], [ROUTES_CS, maps.ROUTE_LOCAL_SYSTEM])
        item.route = "with breakfast"
        payload = json.loads(build_medication_request_resource(item, "urn:uuid:patient").json())
        self.assertNotIn("route", payload["dosageInstruction"][0])


class AllergyManifestationExportTests(PharmacyFixture, TestCase):
    def _export_allergy(self, severity, reaction="", criticality=""):
        from apps.compliance.export import _fhir_bundle

        with platform_admin_context():
            AllergyRecord.objects.create(
                organization=self.org,
                patient=self.patient,
                substance="Amoxicillin",
                substance_code_id="AC10678",
                allergy_type="ALLERGY",
                severity=severity,
                reaction=reaction,
                criticality=criticality,
            )
            bundle = _fhir_bundle(self.patient)
        validate_bundle(bundle)
        return next(
            e["resource"]
            for e in bundle["entry"]
            if e["resource"]["resourceType"] == "AllergyIntolerance"
        )

    def test_anaphylaxis_is_a_coded_manifestation(self):
        allergy = self._export_allergy("ANAPHYLAXIS", "Collapsed after a dose")
        manifestation = allergy["reaction"][0]["manifestation"][0]
        self.assertEqual(manifestation["coding"][0]["code"], "ANAPHYLAXIS")
        self.assertEqual(manifestation["text"], "Collapsed after a dose")

    def test_other_severities_emit_no_reaction(self):
        self.assertNotIn("reaction", self._export_allergy("SEVERE", "Rash"))

    def test_criticality_is_emitted_as_chosen(self):
        self.assertEqual(self._export_allergy("MILD", criticality="high")["criticality"], "high")

    def test_criticality_is_never_derived_from_severity(self):
        self.assertNotIn("criticality", self._export_allergy("ANAPHYLAXIS"))


class FhirR4ConformanceTerminologyExamplesTests(SimpleTestCase):
    def test_examples_are_valid_r4_and_use_package_codes(self):
        for name in ("allergy-edge-anaphylaxis", "medication-routine-national-product"):
            bundle = json.loads((EXAMPLES / f"{name}.json").read_text())
            validate_bundle(bundle)
            for entry in bundle["entry"]:
                text = json.dumps(entry["resource"])
                for cs_id in (maps.ROUTE_CODESYSTEM, maps.MANIFESTATION_CODESYSTEM):
                    url, _v, concepts = kenya_core.codesystem(cs_id)
                    if url in text:
                        self.assertTrue(
                            any(f'"code": "{code}"' in text for code, _ in concepts), name
                        )
