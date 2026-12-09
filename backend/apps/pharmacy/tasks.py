from celery import shared_task

from apps.tenancy.context import platform_admin_context


@shared_task
def send_stock_alerts():
    """Daily: each store's low-stock and expiry alert (apps.pharmacy.stock_alerts)."""
    from . import stock_alerts

    with platform_admin_context():
        return stock_alerts.alert_all()
