"""
Load Kenya Core 1.0.0's drug code systems into the drug index (guide.md
2026-11-30, drug coding).

- `generic-products-cs` → kind PRODUCT (3,019 concepts)
- `active-components-cs` → kind INGREDIENT (2,632 concepts)

Read from the vendored package (fhir_validation/kenya_core/, provenance and
SHA-256 in its SOURCE.md); no code or name is typed here. Entries already in the
index stay as they are (LOCAL) — signed prescriptions and stock point at them —
except a row whose code *and* name are exactly a Kenya Core concept, which is
that concept. A code already used locally for something else is left alone and
reported; it is never renamed.

Reverse removes the loaded concepts that nothing points at and returns the
rest to LOCAL.
"""

from django.db import migrations
from django.db.models import ProtectedError

SYSTEMS = (("generic-products-cs", "PRODUCT"), ("active-components-cs", "INGREDIENT"))


def load(apps, schema_editor):
    from apps.dha_interop.fhir_validation import kenya_core

    Drug = apps.get_model("dha_interop", "NationalDrugIndex")
    for cs_id, kind in SYSTEMS:
        url, version, concepts = kenya_core.codesystem(cs_id)
        existing = {d.code: d for d in Drug.objects.filter(code__in=[c for c, _ in concepts])}
        new = []
        for code, display in concepts:
            row = existing.get(code)
            if row is None:
                new.append(
                    Drug(
                        code=code,
                        generic_name=display,
                        kind=kind,
                        code_system=url,
                        code_system_version=version,
                    )
                )
            elif row.generic_name.strip().casefold() == display.casefold() and not (
                row.form or row.strength
            ):
                row.kind, row.code_system, row.code_system_version = kind, url, version
                row.save(update_fields=["kind", "code_system", "code_system_version"])
            else:
                print(
                    f"\n  drug index: {code} is already a local entry "
                    f"({row.generic_name!r}); left as it is, not {display!r}"
                )
        Drug.objects.bulk_create(new, batch_size=1000)


def unload(apps, schema_editor):
    Drug = apps.get_model("dha_interop", "NationalDrugIndex")
    for row in Drug.objects.exclude(kind="LOCAL").iterator():
        try:
            row.delete()
        except ProtectedError:
            row.kind, row.code_system, row.code_system_version = "LOCAL", "", ""
            row.save(update_fields=["kind", "code_system", "code_system_version"])


class Migration(migrations.Migration):
    dependencies = [("dha_interop", "0010_drug_index_kind")]

    operations = [migrations.RunPython(load, reverse_code=unload)]
