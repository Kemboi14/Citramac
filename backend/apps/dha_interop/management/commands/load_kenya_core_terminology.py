"""
Load Kenya Core's medicines (generic products and active ingredients) from the
vendored package into the national drug index (NationalDrugIndex).

Migration dha_interop 0009 runs the same loader once, so every environment has
the list. Run this command after vendoring a new package version (see
apps/dha_interop/terminology/KENYA_CORE.md): it is idempotent, creates new codes,
updates changed displays, makes codes that left the package inactive, and never
deletes or rewrites a local entry. Each run is recorded as a TerminologySyncRun.

    python manage.py load_kenya_core_terminology
"""

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.dha_interop.models import NationalDrugIndex, TerminologySyncRun
from apps.dha_interop.terminology import kenya_core_drugs


class Command(BaseCommand):
    help = "Load Kenya Core generic products and active ingredients into the drug index."

    def handle(self, *args, **options):
        run = TerminologySyncRun.objects.create(source="NATIONAL_DRUG_INDEX", status="FAILED")
        try:
            with transaction.atomic():
                stats = kenya_core_drugs.load(NationalDrugIndex)
        except Exception as exc:
            run.detail = f"Kenya Core load failed: {exc}"
            run.finished_at = timezone.now()
            run.save(update_fields=["detail", "finished_at"])
            raise
        summary = (
            f"Kenya Core {stats['version']}: {stats['products']} generic products, "
            f"{stats['ingredients']} active ingredients — {stats['created']} created, "
            f"{stats['updated']} updated, {stats['unchanged']} unchanged, "
            f"{stats['deactivated']} made inactive, {len(stats['conflicts'])} local conflicts."
        )
        run.status = "SUCCESS"
        run.records_synced = stats["created"] + stats["updated"] + stats["deactivated"]
        run.detail = "\n".join([summary, *stats["conflicts"]])
        run.finished_at = timezone.now()
        run.save()
        self.stdout.write(summary)
        for conflict in stats["conflicts"]:
            self.stdout.write(self.style.WARNING(conflict))
