import re

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import PatientAddress

KENYA_COUNTIES = (
    "Baringo",
    "Bomet",
    "Bungoma",
    "Busia",
    "Elgeyo-Marakwet",
    "Embu",
    "Garissa",
    "Homa Bay",
    "Isiolo",
    "Kajiado",
    "Kakamega",
    "Kericho",
    "Kiambu",
    "Kilifi",
    "Kirinyaga",
    "Kisii",
    "Kisumu",
    "Kitui",
    "Kwale",
    "Laikipia",
    "Lamu",
    "Machakos",
    "Makueni",
    "Mandera",
    "Marsabit",
    "Meru",
    "Migori",
    "Mombasa",
    "Murang'a",
    "Nairobi",
    "Nakuru",
    "Nandi",
    "Narok",
    "Nyamira",
    "Nyandarua",
    "Nyeri",
    "Samburu",
    "Siaya",
    "Taita-Taveta",
    "Tana River",
    "Tharaka-Nithi",
    "Trans-Nzoia",
    "Turkana",
    "Uasin Gishu",
    "Vihiga",
    "Wajir",
    "West Pokot",
)

COUNTRY_ADDRESS_RULES = {
    "US": {"region_required": True, "postal_code_required": True},
    "CA": {"region_required": True, "postal_code_required": True},
    "AU": {"region_required": True, "postal_code_required": True},
    "GB": {"region_required": False, "postal_code_required": True},
    "IN": {"region_required": False, "postal_code_required": True},
}

_ISO_ALPHA2 = re.compile(r"^[A-Z]{2}$")
_ISO_ALPHA2_CODES = frozenset("""
    AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO
    BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ
    DK DM DO DZ EC EE EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ
    GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS JE JM JO JP KE KG KH KI
    KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN
    MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG
    PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN
    SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY
    UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW
    """.split())
_KENYA_POSTAL_CODE = re.compile(r"^\d{5}$")
_COUNTY_BY_CASEFOLD = {county.casefold(): county for county in KENYA_COUNTIES}
LEGACY_ADDRESS_FIELDS = (
    "address",
    "address_line_2",
    "address_city",
    "county",
    "address_region",
    "address_postal_code",
    "address_country",
    "address_format",
)


def address_configuration():
    return {
        "counties": list(KENYA_COUNTIES),
        # The assigned ISO 3166-1 alpha-2 codes validate_address accepts; the
        # screen names them with the browser's own country names.
        "countries": sorted(_ISO_ALPHA2_CODES),
        "country_rules": COUNTRY_ADDRESS_RULES,
        "kenya_country": {"code": "KE", "name": "Kenya"},
    }


def _clean(value):
    return str(value or "").strip()


def validate_address(raw, *, index=None):
    prefix = f"addresses[{index}]." if index is not None else ""
    errors = {}
    purpose = _clean(raw.get("purpose")).upper()
    address_format = _clean(raw.get("format")).upper()
    if purpose not in dict(PatientAddress.PURPOSE_CHOICES):
        errors[f"{prefix}purpose"] = "Select Residential or Postal."
    if address_format not in dict(PatientAddress.FORMAT_CHOICES):
        errors[f"{prefix}format"] = "Select Local or International."

    address = {
        key: _clean(raw.get(key))
        for key in (
            "po_box_number",
            "street_name",
            "street_number",
            "unit",
            "building_name",
            "city",
            "county",
            "region",
            "postal_code",
            "country_code",
            "country_name",
        )
    }

    if address_format == PatientAddress.FORMAT_LOCAL:
        address["country_code"] = "KE"
        address["country_name"] = "Kenya"
        address["county"] = _COUNTY_BY_CASEFOLD.get(address["county"].casefold(), "")
        if not address["city"]:
            errors[f"{prefix}city"] = "Town is required for a local address."
        if not address["county"]:
            errors[f"{prefix}county"] = "Select a county from Kenya's county list."
        if purpose == PatientAddress.PURPOSE_POSTAL:
            if not address["po_box_number"]:
                errors[f"{prefix}po_box_number"] = (
                    "P.O. Box number is required for a postal address."
                )
            if not _KENYA_POSTAL_CODE.fullmatch(address["postal_code"]):
                errors[f"{prefix}postal_code"] = "Kenyan postal code must contain five digits."
    elif address_format == PatientAddress.FORMAT_INTERNATIONAL:
        if not address["street_name"]:
            errors[f"{prefix}street_name"] = "Street name is required."
        if not address["city"]:
            errors[f"{prefix}city"] = "City or town is required."
        if not address["country_name"]:
            errors[f"{prefix}country_name"] = "Country is required."
        country_code = address["country_code"].upper()
        if not _ISO_ALPHA2.fullmatch(country_code) or country_code not in _ISO_ALPHA2_CODES:
            errors[f"{prefix}country_code"] = "Enter an assigned ISO 3166-1 alpha-2 country code."
        address["country_code"] = country_code
        requirements = COUNTRY_ADDRESS_RULES.get(
            country_code, {"region_required": False, "postal_code_required": False}
        )
        if requirements["region_required"] and not address["region"]:
            errors[f"{prefix}region"] = "State, province, or region is required for this country."
        if requirements["postal_code_required"] and not address["postal_code"]:
            errors[f"{prefix}postal_code"] = "Postal code is required for this country."
    if errors:
        raise ValidationError(errors)
    return {"purpose": purpose, "format": address_format, **address}


def validate_address_list(raw_addresses, *, require_residential=False):
    if not isinstance(raw_addresses, list):
        raise ValidationError({"addresses": "Expected a list of address objects."})
    validated = []
    seen = set()
    for index, raw in enumerate(raw_addresses):
        if not isinstance(raw, dict):
            raise ValidationError({f"addresses[{index}]": "Expected an address object."})
        address = validate_address(raw, index=index)
        if address["purpose"] in seen:
            raise ValidationError({"addresses": "Only one current address per purpose is allowed."})
        seen.add(address["purpose"])
        validated.append(address)
    # One rule for every entry point (2026-12-22): a postal address needs a
    # residential one beside it; an empty list means no fixed address.
    if require_residential and validated and PatientAddress.PURPOSE_RESIDENTIAL not in seen:
        raise ValidationError({"addresses": "A residential address is required."})
    return validated


def _format_address_line(address):
    if (
        address.format == PatientAddress.FORMAT_LOCAL
        and address.purpose == PatientAddress.PURPOSE_POSTAL
    ):
        return address.po_box_number
    parts = [address.street_number, address.street_name]
    return " ".join(part for part in parts if part)


def _format_address(address):
    line = _format_address_line(address)
    if address.format == PatientAddress.FORMAT_LOCAL:
        # The Kenyan one-line form the registration screen composes (meeting
        # 2026-12-18): "P.O. Box 123-00100, Nairobi, Nairobi County".
        county = f"{address.county} County" if address.county else ""
        if address.purpose == PatientAddress.PURPOSE_POSTAL:
            box = line
            if box and not box.upper().replace(".", "").startswith("PO BOX"):
                box = f"P.O. Box {box}"
            if box and address.postal_code:
                box = f"{box}-{address.postal_code}"
            parts = [box, address.city, county]
        else:
            parts = [line, address.unit, address.building_name, address.city, county]
    else:
        parts = [
            line,
            address.unit,
            address.building_name,
            address.city,
            address.region,
            address.postal_code,
            address.country_name,
        ]
    return ", ".join(part for part in parts if part)


def address_row(address):
    return {
        "id": str(address.pk),
        "purpose": address.purpose,
        "format": address.format,
        "po_box_number": address.po_box_number,
        "street_name": address.street_name,
        "street_number": address.street_number,
        "unit": address.unit,
        "building_name": address.building_name,
        "city": address.city,
        "county": address.county,
        "region": address.region,
        "postal_code": address.postal_code,
        "country_code": address.country_code,
        "country_name": address.country_name,
    }


def current_addresses(patient):
    return [
        address_row(item) for item in patient.addresses.filter(is_current=True).order_by("purpose")
    ]


def address_for_display(patient):
    current = list(patient.addresses.filter(is_current=True))
    return next(
        (
            item
            for purpose in (PatientAddress.PURPOSE_RESIDENTIAL, PatientAddress.PURPOSE_POSTAL)
            for item in current
            if item.purpose == purpose
        ),
        None,
    )


def legacy_address_text(patient):
    address = address_for_display(patient)
    return _format_address(address) if address else _clean(patient.address)


# The meeting-2026-12-18 parts on Patient that registration reads back when a
# client is edited. They are filled from the current structured address too,
# so the form opens with that address rather than empty or stale parts.
REGISTRATION_ADDRESS_PARTS = (
    "po_box",
    "postal_code",
    "town",
    "street",
    "unit",
    "city",
    "state_province",
    "country",
)


def sync_legacy_address(patient):
    """Write every flat address field on Patient from its current structured
    address. The only writer of those fields once a structured address exists
    (2026-12-21): `Patient.address` is the composed one-line text."""
    address = address_for_display(patient)
    if address is None:
        values = {field: "" for field in (*LEGACY_ADDRESS_FIELDS, *REGISTRATION_ADDRESS_PARTS)}
    else:
        local = address.format == PatientAddress.FORMAT_LOCAL
        street = " ".join(p for p in (address.street_number, address.street_name) if p)
        # The registration parts carry a Kenyan P.O. Box beside the town: from
        # the current postal address when there is one.
        box = (
            address
            if address.purpose == PatientAddress.PURPOSE_POSTAL
            else patient.addresses.filter(
                is_current=True,
                purpose=PatientAddress.PURPOSE_POSTAL,
                format=PatientAddress.FORMAT_LOCAL,
            ).first()
        )
        if not local or (box and box.format != PatientAddress.FORMAT_LOCAL):
            box = None
        values = {
            "address": _format_address(address),
            "address_line_2": address.unit or address.building_name,
            "address_city": address.city,
            "county": address.county,
            "address_region": address.region,
            "address_postal_code": address.postal_code,
            "address_country": address.country_name,
            "address_format": address.format,
            "po_box": box.po_box_number if box else "",
            "postal_code": box.postal_code if box else address.postal_code,
            "town": address.city if local else "",
            "street": "" if local else street,
            "unit": "" if local else address.unit,
            "city": "" if local else address.city,
            "state_province": "" if local else address.region,
            "country": "" if local else address.country_name,
        }
    for field, value in values.items():
        setattr(patient, field, value)
    if patient.pk:
        patient.save(update_fields=[*values, "updated_at"])


@transaction.atomic
def apply_patient_addresses(patient, data, *, require_residential=False):
    """Apply structured addresses or preserve the legacy-only API contract."""
    if "addresses" not in data:
        if not any(field in data for field in LEGACY_ADDRESS_FIELDS):
            return
        # Old integrations still write their original flat fields. They remain
        # legacy/unverified and are never guessed into structured addresses.
        for field in LEGACY_ADDRESS_FIELDS:
            if field in data:
                setattr(patient, field, data[field] or "")
        fields = [field for field in LEGACY_ADDRESS_FIELDS if field in data]
        if patient.pk and fields:
            patient.save(update_fields=[*fields, "updated_at"])
        return

    validated = validate_address_list(
        data.get("addresses"),
        require_residential=require_residential,
    )
    seen = {address["purpose"] for address in validated}

    current = {item.purpose: item for item in patient.addresses.filter(is_current=True)}
    same = {
        purpose: {key: value for key, value in raw.items() if key != "purpose"}
        == {key: value for key, value in address_row(item).items() if key not in ("id", "purpose")}
        for purpose, item in current.items()
        for raw in validated
        if raw["purpose"] == purpose
    }
    changed = False
    for raw in validated:
        old = current.get(raw["purpose"])
        if old and same.get(raw["purpose"]):
            continue
        if old:
            old.is_current = False
            old.save(update_fields=("is_current", "updated_at"))
        PatientAddress.objects.create(
            patient=patient,
            organization_id=patient.organization_id,
            **raw,
        )
        changed = True
    for purpose, old in current.items():
        if purpose not in seen:
            old.is_current = False
            old.save(update_fields=("is_current", "updated_at"))
            changed = True
    if changed:
        sync_legacy_address(patient)
