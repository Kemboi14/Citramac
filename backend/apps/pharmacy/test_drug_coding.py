"""Drug coding from Kenya Core 1.0.0 (guide.md 2026-11-30): the loaded code
systems, the search, coded allergies, the pharmacist's product → ingredient
links, the allergy check at prescribing and the FHIR codings."""

import json
from pathlib import Path

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APITestCase

from apps.accounts.tokens import issue_tokens
from apps.care_pathway import allergies
from apps.care_pathway.interventions import prescribing_checks
from apps.client_registry.models import AllergyRecord
from apps.dha_interop.fhir_mapper import LOCAL_DRUG_SYSTEM, drug_coding
from apps.dha_interop.fhir_validation import kenya_core
from apps.dha_interop.fhir_validation.validator import validate_bundle
from apps.dha_interop.models import NationalDrugIndex
from apps.tenancy.context import platform_admin_context

from .models import ProductIngredient
from .tests import PharmacyFixture

PRODUCTS = "https://fhir.dha.go.ke/terminology/CodeSystem/generic-products-cs"
INGREDIENTS = "https://fhir.dha.go.ke/terminology/CodeSystem/active-components-cs"


class KenyaCoreDrugIndexTests(TestCase):
    def test_both_code_systems_are_loaded_from_the_package(self):
        for cs_id, kind in (
            ("generic-products-cs", "PRODUCT"),
            ("active-components-cs", "INGREDIENT"),
        ):
            url, version, concepts = kenya_core.codesystem(cs_id)
            loaded = NationalDrugIndex.objects.filter(kind=kind)
            self.assertEqual(loaded.count(), len(concepts), cs_id)
            self.assertEqual(set(loaded.values_list("code_system", flat=True)), {url})
            self.assertEqual(set(loaded.values_list("code_system_version", flat=True)), {version})
            code, display = concepts[0]
            self.assertEqual(NationalDrugIndex.objects.get(pk=code).generic_name, display)

    def test_an_unknown_code_system_is_refused(self):
        with self.assertRaises(KeyError):
            kenya_core.codesystem("no-such-cs")

    def test_coding_uses_the_national_system_only_for_national_entries(self):
        product = NationalDrugIndex.objects.get(pk="GE10410")
        coding = drug_coding(product)
        self.assertEqual((coding.system, coding.code), (PRODUCTS, "GE10410"))
        self.assertEqual(coding.display, "Fluoxetine 20 mg Oral Capsule")
        local = NationalDrugIndex.objects.create(
            code="LOCAL-9", generic_name="Fluoxetine", strength="20mg", form="Tablet"
        )
        self.assertEqual(drug_coding(local).system, LOCAL_DRUG_SYSTEM)
        self.assertEqual(str(local), "Fluoxetine 20mg (Tablet)")


class DrugCodingApiTests(PharmacyFixture, APITestCase):
    def setUp(self):
        super().setUp()
        with platform_admin_context():
            self.product = NationalDrugIndex.objects.get(pk="GE10410")  # Fluoxetine 20 mg capsule
            self.fluoxetine = NationalDrugIndex.objects.get(pk="AC11351")
            self.disulfiram = NationalDrugIndex.objects.get(pk="AC11410")

    def _search(self, q, **params):
        return self.client.get(
            reverse("terminology-drug-index-search"), {"q": q, **params}, **self.auth
        ).data

    def test_search_matches_every_word_lists_national_first_and_filters_by_kind(self):
        codes = [row["code"] for row in self._search("fluoxetine 20")]
        self.assertIn("GE10410", codes)
        self.assertLess(codes.index("GE10410"), codes.index("TEST-001"))
        kinds = {row["kind"] for row in self._search("fluoxetine", kind="INGREDIENT")}
        self.assertEqual(kinds, {"INGREDIENT"})
        self.assertEqual(self._search(""), [])

    def _link(self, product, ingredient, auth=None):
        return self.client.post(
            reverse("pharmacy-product-ingredient-list"),
            {"product": product, "ingredient": ingredient},
            format="json",
            **(auth or self.auth),
        )

    def test_pharmacist_links_ingredients_once_and_ends_a_link_with_a_reason(self):
        created = self._link("GE10410", "AC11351")
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(self._link("GE10410", "AC11351").status_code, 400)
        self.assertEqual(self._link("AC11351", "AC11351").status_code, 400)  # not a product
        self.assertEqual(self._link("GE10410", "GE10410").status_code, 400)  # not an ingredient
        other = {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(self.other_staff)[0]}"}
        self.assertEqual(self._link("GE10410", "AC11410", auth=other).status_code, 403)
        url = reverse("pharmacy-product-ingredient-remove", args=[created.data["id"]])
        self.assertEqual(self.client.post(url, {}, format="json", **self.auth).status_code, 400)
        removed = self.client.post(url, {"reason": "Wrong ingredient"}, format="json", **self.auth)
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(removed.data["removal_reason"], "Wrong ingredient")
        self.assertEqual(self._link("GE10410", "AC11351").status_code, 201)  # can be re-added
        detail = reverse("pharmacy-product-ingredient-detail", args=[created.data["id"]])
        self.assertEqual(self.client.delete(detail, **self.auth).status_code, 405)

    def test_needs_lists_stocked_medicines_with_no_ingredient(self):
        needs = self.client.get(reverse("pharmacy-product-ingredient-needs"), **self.auth).data
        self.assertEqual([row["code"] for row in needs], ["TEST-001"])
        self._link("TEST-001", "AC11351")
        needs = self.client.get(reverse("pharmacy-product-ingredient-needs"), **self.auth).data
        self.assertEqual(needs, [])

    def test_an_allergy_is_coded_by_ingredient_only(self):
        with platform_admin_context():
            allergies.add_record(
                self.patient, self.clinician, {"substance_code": "AC11351", "criticality": "high"}
            )
            record = AllergyRecord.objects.get(patient=self.patient)
            self.assertEqual(
                (record.substance, record.substance_code_id), ("Fluoxetine", "AC11351")
            )
            from rest_framework.exceptions import ValidationError

            with self.assertRaises(ValidationError):
                allergies.update_record(record, self.clinician, {"substance_code": "GE10410"})
            allergies.update_record(record, self.clinician, {"substance_code": ""})
            record.refresh_from_db()
            self.assertIsNone(record.substance_code_id)

    def _allergy(self, substance, code):
        with platform_admin_context():
            return AllergyRecord.objects.create(
                organization=self.org,
                patient=self.patient,
                substance=substance,
                substance_code_id=code,
                allergy_type="ALLERGY",
            )

    def test_a_coded_allergy_matches_a_linked_product_by_code(self):
        # Recorded under a brand name: the name never matches "Fluoxetine 20 mg ...".
        self._allergy("Prozac", "AC11351")
        with platform_admin_context():
            before = prescribing_checks(self.patient, str(self.product), self.product)
            self.assertEqual(before["blocking"], [])
            self.assertTrue(any("ingredients of" in m for m in before["not_checked"]))
            ProductIngredient.objects.create(
                organization=self.org, product=self.product, ingredient=self.fluoxetine
            )
            after = prescribing_checks(self.patient, str(self.product), self.product)
        self.assertEqual(len(after["blocking"]), 1)
        self.assertIn("by ingredient code", after["blocking"][0])

    def test_prescribing_by_ingredient_matches_the_allergy_without_a_link(self):
        self._allergy("Antabuse", "AC11410")
        with platform_admin_context():
            result = prescribing_checks(self.patient, "Disulfiram", self.disulfiram)
        self.assertIn("by ingredient code", result["blocking"][0])

    def test_name_matching_still_applies_and_uncoded_allergies_are_named(self):
        self._allergy("fluoxetine", None)
        with platform_admin_context():
            result = prescribing_checks(self.patient, str(self.product), self.product)
        self.assertIn("by name", result["blocking"][0])
        self.assertTrue(any("not coded" in m for m in result["not_checked"]))

    def test_the_record_export_codes_the_allergy_and_carries_its_status(self):
        from apps.compliance.export import _fhir_bundle

        self._allergy("Amoxicillin", "AC10678")
        with platform_admin_context():
            bundle = _fhir_bundle(self.patient)
        validate_bundle(bundle)
        allergy = next(
            e["resource"]
            for e in bundle["entry"]
            if e["resource"]["resourceType"] == "AllergyIntolerance"
        )
        self.assertEqual(allergy["code"]["coding"][0]["system"], INGREDIENTS)
        self.assertEqual(allergy["code"]["coding"][0]["code"], "AC10678")
        self.assertEqual(allergy["clinicalStatus"]["coding"][0]["code"], "active")
        self.assertEqual(allergy["verificationStatus"]["coding"][0]["code"], "confirmed")


EXAMPLES = Path(__file__).resolve().parents[1] / "dha_interop" / "fhir_examples"
DRUG_EXAMPLES = (
    "medication-routine-national-product",
    "medication-edge-ingredient-only-disulfiram",
    "allergy-routine-coded-ingredient",
    "allergy-omission-not-coded-drug-class",
    "allergy-edge-anaphylaxis",
)


class FhirR4ConformanceDrugCodingExamplesTests(TestCase):
    """The drug-coding examples are valid R4, and every Kenya Core drug coding in
    any published example is a code of the vendored package with its display."""

    def test_examples_are_valid_r4(self):
        for name in DRUG_EXAMPLES:
            validate_bundle(json.loads((EXAMPLES / f"{name}.json").read_text()))

    def test_every_kenya_core_drug_coding_is_the_packages(self):
        concepts = {}
        for cs_id in ("generic-products-cs", "active-components-cs"):
            url, version, pairs = kenya_core.codesystem(cs_id)
            concepts[url] = (version, dict(pairs))
        seen = []

        def walk(node, name):
            if isinstance(node, dict):
                if node.get("system") in concepts:
                    version, codes = concepts[node["system"]]
                    seen.append(node.get("code"))
                    self.assertIn(node.get("code"), codes, name)
                    self.assertEqual(node.get("display"), codes[node["code"]], name)
                    self.assertEqual(node.get("version"), version, name)
                if node.get("system") == LOCAL_DRUG_SYSTEM:
                    self.assertFalse(str(node.get("code", "")).startswith(("GE1", "AC1")), name)
                for value in node.values():
                    walk(value, name)
            elif isinstance(node, list):
                for value in node:
                    walk(value, name)

        for path in sorted(EXAMPLES.parent.parent.glob("*/fhir_examples/*.json")):
            walk(json.loads(path.read_text()), path.name)
        self.assertEqual(sorted(set(seen)), ["AC10678", "AC11410", "GE10410", "GE11503"])

    def test_the_omission_example_has_no_coding(self):
        bundle = json.loads((EXAMPLES / "allergy-omission-not-coded-drug-class.json").read_text())
        allergy = bundle["entry"][1]["resource"]
        self.assertNotIn("coding", allergy["code"])
