from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from .addressing import (
    COUNTRY_ADDRESS_RULES,
    KENYA_COUNTIES,
    address_configuration,
    validate_address,
    validate_address_list,
)


class PatientAddressValidationTests(SimpleTestCase):
    def local(self, **overrides):
        return {
            "purpose": "RESIDENTIAL",
            "format": "LOCAL",
            "city": "Nairobi",
            "county": "Nairobi",
            **overrides,
        }

    def international(self, code, **overrides):
        return {
            "purpose": "RESIDENTIAL",
            "format": "INTERNATIONAL",
            "street_name": "Example Street",
            "city": "Example City",
            "country_code": code,
            "country_name": "Example Country",
            **overrides,
        }

    def test_counties_are_reused_and_canonicalized(self):
        self.assertEqual(len(KENYA_COUNTIES), 47)
        self.assertEqual(address_configuration()["counties"], list(KENYA_COUNTIES))
        address = validate_address(self.local(county="nairobi"))
        self.assertEqual(address["county"], "Nairobi")
        self.assertEqual((address["country_code"], address["country_name"]), ("KE", "Kenya"))

    def test_local_residential_requires_town_and_valid_county_but_not_postal_fields(self):
        with self.assertRaises(ValidationError) as missing_town:
            validate_address(self.local(city=""))
        self.assertIn("city", missing_town.exception.message_dict)
        with self.assertRaises(ValidationError) as invalid_county:
            validate_address(self.local(county="Nairobi County"))
        self.assertIn("county", invalid_county.exception.message_dict)
        result = validate_address(self.local())
        self.assertEqual(result["postal_code"], "")
        self.assertEqual(result["po_box_number"], "")

    def test_local_postal_requires_box_and_five_digit_postcode_preserving_zeroes(self):
        valid = self.local(
            purpose="POSTAL",
            po_box_number="P.O. Box 123",
            postal_code="00100",
        )
        self.assertEqual(validate_address(valid)["postal_code"], "00100")
        for invalid_code in ("", "100", "123456", "12A45"):
            with self.subTest(postal_code=invalid_code):
                with self.assertRaises(ValidationError):
                    validate_address({**valid, "postal_code": invalid_code})
        with self.assertRaises(ValidationError):
            validate_address({**valid, "po_box_number": ""})

    def test_international_common_required_fields_and_alpha2_shape(self):
        for field in ("street_name", "city", "country_name", "country_code"):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                validate_address(self.international("GB", **{field: ""}))
        with self.assertRaises(ValidationError):
            validate_address(self.international("GBR"))
        canonical = validate_address(self.international("gb", postal_code="AB12 3CD"))
        self.assertEqual(canonical["country_code"], "GB")

    def test_country_rules_require_state_and_postal_code_where_configured(self):
        self.assertEqual(
            set(COUNTRY_ADDRESS_RULES),
            {"US", "CA", "AU", "GB", "IN"},
        )
        for code in ("US", "CA", "AU"):
            with self.subTest(country=code):
                with self.assertRaises(ValidationError) as missing_both:
                    validate_address(self.international(code))
                self.assertIn("region", missing_both.exception.message_dict)
                self.assertIn("postal_code", missing_both.exception.message_dict)
                valid = validate_address(
                    self.international(code, region="Region", postal_code="12345")
                )
                self.assertEqual(valid["country_code"], code)
        for code in ("GB", "IN"):
            with self.subTest(country=code):
                with self.assertRaises(ValidationError) as missing_postal:
                    validate_address(self.international(code))
                self.assertIn("postal_code", missing_postal.exception.message_dict)
                self.assertNotIn("region", missing_postal.exception.message_dict)
                validate_address(self.international(code, postal_code="AB12 3CD"))
        self.assertEqual(
            validate_address(self.international("NZ"))["region"],
            "",
        )

    def test_one_current_address_per_purpose_and_required_residential(self):
        residential = self.local()
        postal = self.local(
            purpose="POSTAL",
            po_box_number="P.O. Box 123",
            postal_code="00100",
        )
        self.assertEqual(
            len(validate_address_list([residential, postal], require_residential=True)), 2
        )
        with self.assertRaises(ValidationError):
            validate_address_list([postal], require_residential=True)
        with self.assertRaises(ValidationError):
            validate_address_list([residential, residential])
