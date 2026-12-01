from celery import shared_task

from apps.tenancy.context import platform_admin_context

from . import accommodation


@shared_task
def charge_bed_nights():
    """Count every facility-midnight bed night due and raise its bed-day charge.

    Cross-tenant and idempotent (one BedNight per admission and night) — safe to
    run more than once. See apps.ipd_ward.accommodation.charge_nights.

    Runs in the platform-admin context, as every other beat task does: with no
    tenant set, RLS (FORCE'd on bed stays and nights) would return no rows and
    no night would ever be charged.
    """
    with platform_admin_context():
        return accommodation.charge_nights()
