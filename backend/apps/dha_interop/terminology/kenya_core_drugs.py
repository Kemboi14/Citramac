"""
Kenya Core medicines → `dha_interop.NationalDrugIndex` (KENYA_CORE.md).

Every concept of the two Kenya Core medicine code systems in the vendored
package (fhir_validation/kenya_core/ke.fhir.core-<version>.tgz) becomes one row,
keyed by its Kenya Core code:

- `generic-products-cs` → kind PRODUCT (what is prescribed: "Fluoxetine 20 mg
  Oral Capsule");
- `active-components-cs` → kind INGREDIENT (what an allergy is coded to — Kenya
  Core binds AllergyIntolerance.code to active-components-vs — and what may be
  prescribed by ingredient).

The package gives only code and display, so `generic_name` is the display and
`form` / `strength` stay blank (never parsed out of the display). No code,
system URL or display is typed here: all are read from the package.

`load()` takes the model class so the data migration can pass its historical
model. It is idempotent and never deletes:
- a new code is created; a known one is updated if its display changed;
- a code that is no longer in the package is made inactive (prescriptions and
  allergies reference it; PROTECT foreign keys);
- a local row (no `code_system`) that happens to have the same code is adopted
  only when its name is exactly the Kenya Core display; otherwise it is left
  untouched and reported as a conflict.
"""

from ..fhir_validation import kenya_core

PRODUCTS = "generic-products-cs"
INGREDIENTS = "active-components-cs"
KIND_BY_CODESYSTEM = {PRODUCTS: "PRODUCT", INGREDIENTS: "INGREDIENT"}
BATCH = 1000
# Rows that predate the Kenya Core load keep the system they were always sent with.
LOCAL_DRUG_SYSTEM = "urn:citramac:national-drug-index"


def package_entries():
    """[(code, system_url, kind, display)] for both code systems, package order."""
    entries, seen = [], set()
    for cs_id, kind in KIND_BY_CODESYSTEM.items():
        system = kenya_core.codesystem(cs_id)["url"]
        for code, display in kenya_core.codesystem_concepts(cs_id):
            if code in seen:
                # The table is keyed by code alone; a code shared by both systems
                # would need a different key. None is in 1.0.0 — fail if one appears.
                raise ValueError(f"Kenya Core code {code} is in more than one drug code system")
            seen.add(code)
            entries.append((code, system, kind, display))
    return entries


def load(model):
    """Load the package's medicines into `model` (NationalDrugIndex). Returns counts."""
    version = kenya_core.package_version()
    entries = package_entries()
    systems = {system for _, system, _, _ in entries}
    existing = {row.code: row for row in model.objects.all()}

    stats = {
        "version": version,
        "products": sum(1 for e in entries if e[2] == "PRODUCT"),
        "ingredients": sum(1 for e in entries if e[2] == "INGREDIENT"),
        "created": 0,
        "updated": 0,
        "unchanged": 0,
        "deactivated": 0,
        "conflicts": [],
    }
    to_create, to_update = [], []
    fields = ["generic_name", "code_system", "kind", "active", "source_version"]
    for code, system, kind, display in entries:
        row = existing.get(code)
        if row is None:
            to_create.append(
                model(
                    code=code,
                    generic_name=display,
                    code_system=system,
                    kind=kind,
                    active=True,
                    source_version=version,
                )
            )
            continue
        if row.code_system != system and not (
            row.code_system == "" and row.generic_name == display
        ):
            stats["conflicts"].append(
                f"{code}: local entry {row.generic_name!r} kept; Kenya Core has {display!r}"
            )
            continue
        wanted = {
            "generic_name": display,
            "code_system": system,
            "kind": kind,
            "active": True,
            "source_version": version,
        }
        if all(getattr(row, field) == value for field, value in wanted.items()):
            stats["unchanged"] += 1
            continue
        for field, value in wanted.items():
            setattr(row, field, value)
        to_update.append(row)

    package_codes = {code for code, _, _, _ in entries}
    for row in existing.values():
        if row.code_system in systems and row.code not in package_codes and row.active:
            row.active = False
            to_update.append(row)
            stats["deactivated"] += 1

    model.objects.bulk_create(to_create, batch_size=BATCH)
    model.objects.bulk_update(to_update, fields, batch_size=BATCH)
    stats["created"] = len(to_create)
    stats["updated"] = len(to_update) - stats["deactivated"]
    return stats


def coding(drug):
    """FHIR Coding for a NationalDrugIndex row: the Kenya Core system when the row
    came from the package, the local index otherwise (rows entered before it)."""
    if drug.code_system:
        return {"system": drug.code_system, "code": drug.code, "display": drug.generic_name}
    return {"system": LOCAL_DRUG_SYSTEM, "code": drug.code, "display": drug.generic_name}
