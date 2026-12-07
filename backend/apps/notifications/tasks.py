import structlog
from celery import shared_task

from apps.tenancy.context import platform_admin_context

from .email import send_html_email

logger = structlog.get_logger(__name__)


def _load_organization(organization_id):
    """
    Loads the Organization (if any) under platform_admin_context() — shared
    by every task below so each one resolves that tenant's own configured
    channel (SMTP or SMS gateway) rather than always the platform default.
    """
    from apps.tenancy.models import Organization

    organization = None
    if organization_id:
        with platform_admin_context():
            organization = Organization.objects.filter(pk=organization_id).first()
    return organization


def _resolve_connection(organization_id):
    """
    Delegates to apps.notifications.email's org -> platform -> settings.py
    resolution for the Organization loaded above.
    """
    from apps.notifications.email import get_email_connection_and_sender

    return get_email_connection_and_sender(_load_organization(organization_id))


@shared_task
def send_otp_sms(phone, code, purpose, organization_id=None):
    """
    SMS delivery for login OTPs (docs/14-TENANT-BRANDED-LOGIN-UX.md) when a
    user's preferred_mfa_channel is SMS. Routes through the caller's own
    organization's Onfon Media gateway when configured
    (apps.notifications.sms), else the platform default, else settings.py's
    ONFON_* env vars, else an honest stub log — never raises, since the OTP
    itself is still valid and verifiable via the email channel or the
    sandbox log in dev even when SMS delivery fails or nothing is
    configured. Never logs the code itself outside the SMS body.
    """
    from apps.notifications.sms import send_sms

    organization = _load_organization(organization_id)
    message = f"Your CITRAMAC verification code is {code}. It expires in 10 minutes."
    send_sms(phone, message, organization=organization)


@shared_task
def send_otp_email(email, code, purpose, organization_id=None):
    """
    Dispatches OTP codes for the auth flow (docs/05-AUTHENTICATION-FLOW.md).
    Routes through the caller's own organization's SMTP when configured
    (apps.notifications.email), else the platform default, else the
    settings.py backend — captured by Mailhog in dev
    (docs/12-DEVOPS-DEPLOYMENT.md §12.1). Never logs the code itself outside
    the email body.
    """
    subject_by_purpose = {
        "ACTIVATION": "Your CITRAMAC activation code",
        "LOGIN_2FA": "Your CITRAMAC login code",
        "RESET": "Your CITRAMAC password reset code",
    }
    connection, from_email = _resolve_connection(organization_id)
    subject = subject_by_purpose.get(purpose, "Your CITRAMAC verification code")
    send_html_email(
        subject=subject,
        template_name="notifications/emails/otp_email.html",
        context={
            "intro": subject + ":",
            "code": code,
            "expires_minutes": 10,
        },
        plain_message=(
            f"Your verification code is {code}. It expires in 10 minutes and can "
            "only be used once. If you didn't request this, you can ignore this email."
        ),
        from_email=from_email,
        recipient_list=[email],
        connection=connection,
    )


DELIVERY_MAX_ATTEMPTS = 5
DELIVERY_BACKOFF_BASE_SECONDS = 300


def _send_delivery_email(delivery):
    """Returns (status, error)."""
    from django.conf import settings

    from .backends import smtp_not_configured
    from .models import NotificationDelivery

    connection, from_email = _resolve_connection(delivery.organization_id)
    if connection is None and smtp_not_configured(settings.EMAIL_BACKEND):
        # production.py's no-SMTP fallback prints mail to the container log.
        # For an event notice that is not delivery, so it is recorded as such.
        return NotificationDelivery.STATUS_NOT_CONFIGURED, "No SMTP server is configured."
    context = {**delivery.html_context}
    send_html_email(
        subject=delivery.subject,
        template_name=delivery.html_template or "notifications/emails/notice_email.html",
        context=context,
        plain_message=delivery.body_text,
        from_email=from_email,
        recipient_list=[delivery.address],
        connection=connection,
        reply_to=[delivery.reply_to] if delivery.reply_to else None,
    )
    return NotificationDelivery.STATUS_SENT, ""


def _send_delivery_sms(delivery):
    from apps.notifications.sms import _post_to_onfon, get_sms_credentials

    from .models import NotificationDelivery

    credentials = get_sms_credentials(_load_organization(delivery.organization_id))
    if credentials is None:
        return NotificationDelivery.STATUS_NOT_CONFIGURED, "No SMS gateway is configured."
    ok, detail = _post_to_onfon(credentials, delivery.address, delivery.body_text)
    if ok:
        return NotificationDelivery.STATUS_SENT, ""
    if detail.get("reason") == "outcome_unknown":
        # Never resent: a repeat tells whoever reads the phone again that the
        # person attends a mental-health service (audit 2026-12-07).
        return (
            NotificationDelivery.STATUS_FAILED,
            "The SMS gateway did not answer in time; it may have been sent, so it is not retried.",
        )
    raise RuntimeError(f"SMS gateway refused the message: {detail}")


@shared_task
def deliver_notification(delivery_id):
    """
    Sends one queued NotificationDelivery. The row is claimed with
    SELECT ... FOR UPDATE SKIP LOCKED, so this task and the periodic sweep
    can never send the same delivery twice. A failed attempt goes back to
    PENDING with an exponential backoff until DELIVERY_MAX_ATTEMPTS, then
    FAILED; a missing SMTP/SMS configuration is NOT_CONFIGURED straight
    away, since retrying can't fix it.
    """
    from datetime import timedelta

    from django.db import transaction
    from django.db.models import Q
    from django.utils import timezone

    from .models import NotificationDelivery

    with transaction.atomic():
        delivery = (
            NotificationDelivery.objects.select_for_update(skip_locked=True)
            .filter(pk=delivery_id, status=NotificationDelivery.STATUS_PENDING)
            # Not before its backoff: the sweep may have queued it twice.
            .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=timezone.now()))
            .first()
        )
        if delivery is None:
            return
        delivery.attempts += 1
        try:
            if delivery.channel == NotificationDelivery.CHANNEL_EMAIL:
                status, error = _send_delivery_email(delivery)
            else:
                status, error = _send_delivery_sms(delivery)
        except Exception as exc:  # noqa: BLE001 — any transport failure is retried
            error = f"{type(exc).__name__}: {exc}"
            if delivery.attempts >= DELIVERY_MAX_ATTEMPTS:
                status = NotificationDelivery.STATUS_FAILED
            else:
                status = NotificationDelivery.STATUS_PENDING
                delivery.next_attempt_at = timezone.now() + timedelta(
                    seconds=DELIVERY_BACKOFF_BASE_SECONDS * 2 ** (delivery.attempts - 1)
                )
        delivery.status = status
        delivery.last_error = error
        if status == NotificationDelivery.STATUS_SENT:
            delivery.sent_at = timezone.now()
            delivery.next_attempt_at = None
        delivery.save()

    log = logger.info if status == NotificationDelivery.STATUS_SENT else logger.error
    log(
        "notification_delivery",
        delivery_id=str(delivery.id),
        channel=delivery.channel,
        status=status,
        attempts=delivery.attempts,
        error=error or None,
    )


@shared_task
def retry_pending_deliveries():
    """Periodic sweep: re-attempt every PENDING delivery that is due."""
    from django.db.models import Q
    from django.utils import timezone

    from .models import NotificationDelivery

    due = NotificationDelivery.objects.filter(
        Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=timezone.now()),
        status=NotificationDelivery.STATUS_PENDING,
    ).values_list("id", flat=True)[:500]
    # Queued, not sent here: one slow gateway must not hold this sweep (and its
    # time limit) through 500 sends in a row (audit 2026-12-07).
    for delivery_id in due:
        deliver_notification.apply_async((str(delivery_id),), ignore_result=True)
