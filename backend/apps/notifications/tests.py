from unittest.mock import patch

from django.core import mail
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase

from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.crypto import encrypt_value
from apps.tenancy.models import Organization, PlatformEmailSettings, PlatformSmsSettings

from .email import get_email_connection_and_sender
from .sms import get_sms_credentials, normalize_msisdn, send_sms


class EmailConnectionResolutionTests(TestCase):
    """
    The org -> platform -> settings.py fallback chain behind the "each
    tenant configures their own email" feature (apps/notifications/email.py).
    Uses locmem so no real SMTP dial happens, but still proves each layer
    picks its own from_email and only falls through when the layer above
    has nothing configured.
    """

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        self.addCleanup(lambda: PlatformEmailSettings.objects.all().delete())
        self.addCleanup(mail.outbox.clear)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Fallback Org", slug="fallback-org", facility_type="CLINIC"
            )

    def test_no_org_and_no_platform_settings_uses_default_backend(self):
        connection, from_email = get_email_connection_and_sender(None)
        self.assertIsNone(connection)
        from django.conf import settings

        self.assertEqual(from_email, settings.DEFAULT_FROM_EMAIL)

    def test_platform_settings_used_when_org_has_none(self):
        PlatformEmailSettings.objects.create(
            pk=1,
            host="smtp.platform.example",
            port=587,
            host_user="platform@example.com",
            host_password_encrypted=encrypt_value("platform-password"),
            use_tls=True,
            default_from_email="CITRAMAC <platform@example.com>",
        )
        connection, from_email = get_email_connection_and_sender(self.org)
        self.assertIsNotNone(connection)
        self.assertEqual(connection.host, "smtp.platform.example")
        self.assertEqual(from_email, "CITRAMAC <platform@example.com>")

    def test_org_settings_take_priority_over_platform(self):
        PlatformEmailSettings.objects.create(
            pk=1, host="smtp.platform.example", port=587, default_from_email="platform@example.com"
        )
        self.org.email_host = "mail.tenant.example"
        self.org.email_port = 465
        self.org.email_use_tls = False
        self.org.email_use_ssl = True
        self.org.email_host_user = "tenant@example.com"
        self.org.email_host_password_encrypted = encrypt_value("tenant-password")
        self.org.email_from_address = "Tenant <tenant@example.com>"
        with platform_admin_context():
            self.org.save()

        connection, from_email = get_email_connection_and_sender(self.org)
        self.assertEqual(connection.host, "mail.tenant.example")
        self.assertEqual(connection.port, 465)
        self.assertTrue(connection.use_ssl)
        self.assertEqual(from_email, "Tenant <tenant@example.com>")


class OrganizationEmailFallbackTests(TestCase):
    """
    An org's own SMTP settings failing must not lose the email — a login OTP
    that never arrives locks the user out. The message is re-sent through the
    platform with the platform's From: address (OrganizationEmailBackend).
    """

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        self.addCleanup(lambda: PlatformEmailSettings.objects.all().delete())
        self.addCleanup(mail.outbox.clear)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Fallback Org", slug="fallback-org", facility_type="CLINIC"
            )

    def _send_otp(self):
        from .tasks import send_otp_email

        send_otp_email(
            email="staff@fallback-org.example",
            code="123456",
            purpose="LOGIN_2FA",
            organization_id=self.org.id,
        )

    def test_unreachable_org_smtp_falls_back_to_platform(self):
        from django.conf import settings

        from .email import OrganizationEmailBackend

        self.org.email_host = "kennedy@fallback-org.example"
        self.org.email_from_address = "Fallback Org <noreply@fallback-org.example>"
        with platform_admin_context():
            self.org.save()

        with patch.object(
            OrganizationEmailBackend, "open", side_effect=OSError("Name or service not known")
        ):
            self._send_otp()

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].from_email, settings.DEFAULT_FROM_EMAIL)
        self.assertEqual(mail.outbox[0].to, ["staff@fallback-org.example"])

    def test_refused_org_from_address_resent_with_platform_sender(self):
        from smtplib import SMTPSenderRefused

        from django.core.mail.backends.smtp import EmailBackend

        PlatformEmailSettings.objects.create(
            pk=1,
            host="smtp.platform.example",
            port=587,
            default_from_email="CITRAMAC <platform@example.com>",
        )
        self.org.email_from_address = "Citramac"
        with platform_admin_context():
            self.org.save()

        delivered = []

        def fake_send(backend, messages):
            if messages[0].from_email == "Citramac":
                raise SMTPSenderRefused(501, b"sender address must contain a domain", "Citramac")
            delivered.extend(messages)
            return len(messages)

        with patch.object(EmailBackend, "send_messages", autospec=True, side_effect=fake_send):
            self._send_otp()

        self.assertEqual(len(delivered), 1)
        self.assertEqual(delivered[0].from_email, "CITRAMAC <platform@example.com>")

    def test_failure_raised_when_platform_has_no_real_delivery_route(self):
        from django.test import override_settings

        from .email import OrganizationEmailBackend

        self.org.email_host = "mail.fallback-org.example"
        with platform_admin_context():
            self.org.save()

        with override_settings(EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend"):
            with patch.object(OrganizationEmailBackend, "open", side_effect=OSError("refused")):
                with self.assertRaises(OSError):
                    self._send_otp()


class SendOtpEmailTaskTests(TestCase):
    """
    apps.notifications.tasks.send_otp_email actually routes through the
    resolved connection/from_email rather than always using Django's
    globally configured backend — the "make it actually take effect" half
    of per-tenant SMTP, not just storing the settings.
    """

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        self.addCleanup(lambda: PlatformEmailSettings.objects.all().delete())
        with platform_admin_context():
            # Deliberately no email_host: proves the org's own from_email
            # applies even when it's only relaying through the platform's
            # SMTP (or, in this test, the locmem default) rather than a
            # server of its own.
            self.org = Organization.objects.create(
                name="Otp Org",
                slug="otp-org",
                facility_type="CLINIC",
                email_from_address="Otp Org <notifications@otp-org.example>",
            )

    def test_uses_organizations_own_from_address_when_configured(self):
        from .tasks import send_otp_email

        send_otp_email(
            email="staff@otp-org.example",
            code="123456",
            purpose="LOGIN_2FA",
            organization_id=self.org.id,
        )
        self.assertEqual(mail.outbox[-1].from_email, "Otp Org <notifications@otp-org.example>")
        self.assertEqual(mail.outbox[-1].to, ["staff@otp-org.example"])


class NormalizeMsisdnTests(TestCase):
    """
    Onfon expects a bare '254...' MSISDN, but User.phone/Patient.contact_phone
    are free-text CharFields — proves the common Kenyan input shapes all
    normalize to the same wire format.
    """

    def test_leading_zero_becomes_254(self):
        self.assertEqual(normalize_msisdn("0712345678"), "254712345678")

    def test_plus_254_strips_to_254(self):
        self.assertEqual(normalize_msisdn("+254712345678"), "254712345678")

    def test_bare_254_is_unchanged(self):
        self.assertEqual(normalize_msisdn("254712345678"), "254712345678")

    def test_bare_msisdn_without_leading_zero_gets_254_prefixed(self):
        self.assertEqual(normalize_msisdn("712345678"), "254712345678")


class SmsCredentialResolutionTests(TestCase):
    """
    The org -> platform -> settings.py fallback chain behind the "each
    tenant configures their own SMS gateway" feature
    (apps/notifications/sms.py) — same shape as
    EmailConnectionResolutionTests above.
    """

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        self.addCleanup(lambda: PlatformSmsSettings.objects.all().delete())
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="SMS Fallback Org", slug="sms-fallback-org", facility_type="CLINIC"
            )

    def test_nothing_configured_anywhere_returns_none(self):
        self.assertIsNone(get_sms_credentials(self.org))
        self.assertIsNone(get_sms_credentials(None))

    def test_platform_settings_used_when_org_has_none(self):
        PlatformSmsSettings.objects.create(
            pk=1,
            sender_id="CITRAMAC",
            client_id="platform-client",
            access_key_encrypted=encrypt_value("platform-access-key"),
            api_key_encrypted=encrypt_value("platform-api-key"),
        )
        credentials = get_sms_credentials(self.org)
        self.assertEqual(credentials["sender_id"], "CITRAMAC")
        self.assertEqual(credentials["access_key"], "platform-access-key")

    def test_org_settings_take_priority_over_platform(self):
        PlatformSmsSettings.objects.create(
            pk=1,
            sender_id="CITRAMAC",
            client_id="platform-client",
            access_key_encrypted=encrypt_value("platform-access-key"),
            api_key_encrypted=encrypt_value("platform-api-key"),
        )
        self.org.sms_sender_id = "TENANT"
        self.org.sms_client_id = "tenant-client"
        self.org.sms_access_key_encrypted = encrypt_value("tenant-access-key")
        self.org.sms_api_key_encrypted = encrypt_value("tenant-api-key")
        with platform_admin_context():
            self.org.save()

        credentials = get_sms_credentials(self.org)
        self.assertEqual(credentials["sender_id"], "TENANT")
        self.assertEqual(credentials["client_id"], "tenant-client")
        self.assertEqual(credentials["access_key"], "tenant-access-key")
        self.assertEqual(credentials["api_key"], "tenant-api-key")

    def test_partial_org_configuration_is_treated_as_not_configured(self):
        # Sender ID alone (no keys) must fall through to the platform/env
        # tier, not be treated as "configured" with blank credentials.
        self.org.sms_sender_id = "TENANT"
        with platform_admin_context():
            self.org.save()
        self.assertIsNone(get_sms_credentials(self.org))


class SendSmsTests(TestCase):
    """
    apps.notifications.sms.send_sms actually calls Onfon's SendBulkSMS API
    with the resolved credentials, and degrades to an honest no-op when
    nothing is configured — the "make it actually take effect" half of
    per-tenant SMS, not just storing the settings.
    """

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        self.addCleanup(lambda: PlatformSmsSettings.objects.all().delete())
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Sms Org",
                slug="sms-org",
                facility_type="CLINIC",
                sms_sender_id="CITRAMAC",
                sms_client_id="client-123",
                sms_access_key_encrypted=encrypt_value("access-key-123"),
                sms_api_key_encrypted=encrypt_value("api-key-123"),
            )

    def test_returns_false_and_does_not_call_gateway_when_not_configured(self):
        unconfigured_org = Organization(name="No Sms", slug="no-sms", facility_type="CLINIC")
        with patch("apps.notifications.sms.requests.post") as mock_post:
            result = send_sms("0712345678", "Hello", organization=unconfigured_org)
        self.assertFalse(result)
        mock_post.assert_not_called()

    def test_sends_via_onfon_with_resolved_credentials(self):
        mock_response = type(
            "Resp",
            (),
            {
                "ok": True,
                "status_code": 200,
                "raise_for_status": lambda self: None,
                "json": lambda self: {"ErrorCode": 0, "ErrorDescription": "Success", "Data": []},
            },
        )()
        with patch("apps.notifications.sms.requests.post", return_value=mock_response) as mock_post:
            result = send_sms("0712345678", "Your code is 123456", organization=self.org)

        self.assertTrue(result)
        mock_post.assert_called_once()
        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs["headers"]["AccessKey"], "access-key-123")
        self.assertEqual(kwargs["json"]["ApiKey"], "api-key-123")
        self.assertEqual(kwargs["json"]["ClientId"], "client-123")
        self.assertEqual(kwargs["json"]["SenderId"], "CITRAMAC")
        self.assertEqual(kwargs["json"]["MessageParameters"][0]["Number"], "254712345678")
        self.assertEqual(kwargs["json"]["MessageParameters"][0]["Text"], "Your code is 123456")

    def test_gateway_rejection_returns_false(self):
        mock_response = type(
            "Resp",
            (),
            {
                "ok": True,
                "status_code": 200,
                "raise_for_status": lambda self: None,
                "json": lambda self: {"ErrorCode": 4, "ErrorDescription": "Insufficient balance"},
            },
        )()
        with patch("apps.notifications.sms.requests.post", return_value=mock_response):
            result = send_sms("0712345678", "Hello", organization=self.org)
        self.assertFalse(result)


class SendOtpSmsTaskTests(TestCase):
    """
    apps.notifications.tasks.send_otp_sms actually routes through the
    resolved Onfon credentials rather than only logging a stub, mirroring
    SendOtpEmailTaskTests above.
    """

    def setUp(self):
        self.addCleanup(clear_tenant_context)
        self.addCleanup(lambda: PlatformSmsSettings.objects.all().delete())
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Otp Sms Org",
                slug="otp-sms-org",
                facility_type="CLINIC",
                sms_sender_id="CITRAMAC",
                sms_client_id="client-123",
                sms_access_key_encrypted=encrypt_value("access-key-123"),
                sms_api_key_encrypted=encrypt_value("api-key-123"),
            )

    def test_calls_send_sms_with_resolved_organization(self):
        from .tasks import send_otp_sms

        with patch("apps.notifications.sms.send_sms") as mock_send_sms:
            send_otp_sms(
                phone="0712345678", code="654321", purpose="LOGIN_2FA", organization_id=self.org.id
            )

        mock_send_sms.assert_called_once()
        args, kwargs = mock_send_sms.call_args
        self.assertEqual(args[0], "0712345678")
        self.assertIn("654321", args[1])
        self.assertEqual(kwargs["organization"].id, self.org.id)


class NotificationDeliveryTests(TestCase):
    """apps.notifications.dispatch + tasks.deliver_notification — the durable outbox."""

    def setUp(self):
        from apps.accounts.models import User

        self.addCleanup(clear_tenant_context)
        self.addCleanup(mail.outbox.clear)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Outbox Org", slug="outbox-org", facility_type="CLINIC"
            )
            self.user = User.objects.create_user(
                email="admin@outbox.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
                phone="0712345678",
            )

    def _notify(self, key="evt:1"):
        from .dispatch import EmailContent, notify
        from .models import Notification

        with self.captureOnCommitCallbacks(execute=True):
            return notify(
                [self.user],
                category=Notification.CATEGORY_SUBSCRIPTION,
                title="Heads up",
                body="Something is due.",
                dedupe_key=key,
                organization_id=self.org.id,
                email=EmailContent(
                    subject="Heads up",
                    body_text="Something is due.",
                    context={"heading": "Heads up", "paragraphs": ["Something is due."]},
                ),
                sms_text="Something is due.",
            )

    def test_email_is_sent_and_recorded(self):
        from .models import NotificationDelivery

        with patch("apps.notifications.sms.requests.post"):
            self._notify()
        email = NotificationDelivery.objects.get(channel="EMAIL")
        self.assertEqual(email.status, NotificationDelivery.STATUS_SENT)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Something is due.", mail.outbox[0].alternatives[0][0])

    def test_same_event_is_never_sent_twice(self):
        from .models import Notification, NotificationDelivery

        self.assertEqual(self._notify(), 1)
        self.assertEqual(self._notify(), 0)
        self.assertEqual(Notification.objects.filter(recipient=self.user).count(), 1)
        self.assertEqual(NotificationDelivery.objects.filter(channel="EMAIL").count(), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_missing_sms_gateway_is_recorded_not_silently_sent(self):
        from .models import NotificationDelivery

        self._notify()
        sms = NotificationDelivery.objects.get(channel="SMS")
        self.assertEqual(sms.status, NotificationDelivery.STATUS_NOT_CONFIGURED)

    def test_console_email_backend_counts_as_not_configured(self):
        from .models import NotificationDelivery

        with self.settings(EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend"):
            self._notify()
        email = NotificationDelivery.objects.get(channel="EMAIL")
        self.assertEqual(email.status, NotificationDelivery.STATUS_NOT_CONFIGURED)

    def test_transport_failure_backs_off_then_fails(self):
        from .models import NotificationDelivery
        from .tasks import DELIVERY_MAX_ATTEMPTS, deliver_notification

        with patch("apps.notifications.tasks.send_html_email", side_effect=OSError("SMTP down")):
            self._notify()
            email = NotificationDelivery.objects.get(channel="EMAIL")
            self.assertEqual(email.status, NotificationDelivery.STATUS_PENDING)
            self.assertIsNotNone(email.next_attempt_at)
            for _ in range(DELIVERY_MAX_ATTEMPTS - 1):
                deliver_notification(str(email.id))
        email.refresh_from_db()
        self.assertEqual(email.status, NotificationDelivery.STATUS_FAILED)
        self.assertEqual(email.attempts, DELIVERY_MAX_ATTEMPTS)
        self.assertIn("SMTP down", email.last_error)


class EmailTemplateBrandingTests(SimpleTestCase):
    def test_all_branded_emails_show_tagline_below_header(self):
        templates = [
            "notifications/emails/invite_email.html",
            "notifications/emails/otp_email.html",
            "notifications/emails/notice_email.html",
            "notifications/emails/nacada_report_email.html",
            "notifications/emails/risk_alert_email.html",
        ]

        for template in templates:
            with self.subTest(template=template):
                rendered = render_to_string(template)
                tagline_position = rendered.index("Mental Health Care Done Right")
                name = rendered.index(">CITRAMAC")
                self.assertGreater(tagline_position, name)
                if template in (
                    "notifications/emails/invite_email.html",
                    "notifications/emails/otp_email.html",
                ):
                    # Tagline directly under the name, inside the header.
                    self.assertLess(tagline_position, rendered.index("</table>", name))
                else:
                    self.assertGreater(tagline_position, rendered.index("</tr>", name))

    def test_invite_and_mfa_emails_carry_the_emblem_inside_the_email(self):
        from io import BytesIO
        from unittest.mock import patch

        from django.core import mail
        from PIL import Image

        from .email import send_html_email

        buffer = BytesIO()
        Image.new("RGBA", (40, 40), (255, 0, 0, 255)).save(buffer, format="PNG")

        with patch("apps.notifications.email._platform_icon_png", return_value=buffer.getvalue()):
            for template in (
                "notifications/emails/invite_email.html",
                "notifications/emails/otp_email.html",
            ):
                with self.subTest(template=template):
                    mail.outbox.clear()
                    send_html_email(
                        "Subject",
                        template,
                        {"code": "123456", "expires_minutes": 10, "activation_link": "https://x"},
                        "plain",
                        "from@example.test",
                        ["to@example.test"],
                        None,
                    )
                    message = mail.outbox[0].message()
                    self.assertIn('src="cid:citramac-emblem"', mail.outbox[0].alternatives[0][0])
                    self.assertEqual(message.get_content_subtype(), "related")
                    images = [
                        part for part in message.walk() if part.get_content_type() == "image/png"
                    ]
                    self.assertEqual(len(images), 1)
                    self.assertEqual(images[0]["Content-ID"], "<citramac-emblem>")

    def test_emails_without_the_emblem_attach_nothing(self):
        from django.core import mail

        from .email import send_html_email

        mail.outbox.clear()
        send_html_email(
            "Subject",
            "notifications/emails/notice_email.html",
            {},
            "plain",
            "from@example.test",
            ["to@example.test"],
            None,
        )
        self.assertEqual(mail.outbox[0].attachments, [])


class EmailEmblemSourceTests(TestCase):
    def test_platform_email_emblem_set_by_super_admin_is_used(self):
        from io import BytesIO

        from django.core import mail
        from django.core.files.base import ContentFile
        from PIL import Image

        from apps.tenancy.models import PlatformBranding

        from .email import send_html_email

        buffer = BytesIO()
        Image.new("RGBA", (400, 400), (255, 0, 0, 255)).save(buffer, format="PNG")
        branding = PlatformBranding.get_solo()
        branding.icon.save("icon.png", ContentFile(buffer.getvalue()), save=True)
        self.addCleanup(branding.icon.delete, save=False)

        send_html_email(
            "Subject",
            "notifications/emails/otp_email.html",
            {"code": "123456", "expires_minutes": 10},
            "plain",
            "from@example.test",
            ["to@example.test"],
            None,
        )
        images = [
            part
            for part in mail.outbox[-1].message().walk()
            if part.get_content_type() == "image/png"
        ]
        data = images[0].get_payload(decode=True)
        self.assertLessEqual(max(Image.open(BytesIO(data)).size), 96)

    def test_a_wide_icon_keeps_its_proportions(self):
        from io import BytesIO

        from django.core import mail
        from django.core.files.base import ContentFile
        from PIL import Image

        from apps.tenancy.models import PlatformBranding

        from .email import send_html_email

        buffer = BytesIO()
        Image.new("RGBA", (200, 100), (255, 255, 255, 255)).save(buffer, format="PNG")
        branding = PlatformBranding.get_solo()
        branding.icon.save("wide.png", ContentFile(buffer.getvalue()), save=True)
        self.addCleanup(branding.icon.delete, save=False)

        send_html_email(
            "Subject",
            "notifications/emails/otp_email.html",
            {"code": "123456", "expires_minutes": 10},
            "plain",
            "from@example.test",
            ["to@example.test"],
            None,
        )
        html = mail.outbox[-1].alternatives[0][0]
        self.assertIn('width="96" height="48"', html)

    def test_unreadable_platform_icon_uses_no_emblem(self):
        from django.core import mail
        from django.core.files.base import ContentFile

        from apps.tenancy.models import PlatformBranding

        from .email import send_html_email

        branding = PlatformBranding.get_solo()
        branding.icon.save("icon.svg", ContentFile(b"<svg></svg>"), save=True)
        self.addCleanup(branding.icon.delete, save=False)

        send_html_email(
            "Subject",
            "notifications/emails/otp_email.html",
            {"code": "123456", "expires_minutes": 10},
            "plain",
            "from@example.test",
            ["to@example.test"],
            None,
        )
        images = [
            part
            for part in mail.outbox[-1].message().walk()
            if part.get_content_type() == "image/png"
        ]
        self.assertEqual(images, [])


class NotificationApiTests(TestCase):
    def setUp(self):
        from apps.accounts.models import User
        from apps.accounts.tokens import issue_tokens

        from .models import Notification

        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            org = Organization.objects.create(
                name="Api Org", slug="api-org", facility_type="CLINIC"
            )
            self.me = User.objects.create_user(
                email="me@api.test", password="Password123!", organization=org, is_active=True
            )
            self.other = User.objects.create_user(
                email="other@api.test", password="Password123!", organization=org, is_active=True
            )
            Notification.objects.create(recipient=self.me, category="SYSTEM", title="Mine")
            Notification.objects.create(recipient=self.other, category="SYSTEM", title="Theirs")
        access, _ = issue_tokens(self.me)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {access}"}

    def test_users_see_only_their_own_notifications(self):
        from django.urls import reverse

        response = self.client.get(reverse("notification-list"), **self.auth)
        self.assertEqual([n["title"] for n in response.json()["results"]], ["Mine"])
        count = self.client.get(reverse("notification-unread-count"), **self.auth)
        self.assertEqual(count.json()["count"], 1)

    def test_list_filters_by_category_and_unread(self):
        from django.urls import reverse

        from .models import Notification

        with platform_admin_context():
            Notification.objects.create(
                recipient=self.me, category="SUBSCRIPTION", title="Renew", is_read=True
            )
        url = reverse("notification-list")
        by_category = self.client.get(url, {"category": "SUBSCRIPTION"}, **self.auth).json()
        self.assertEqual([n["title"] for n in by_category["results"]], ["Renew"])
        unread = self.client.get(url, {"unread": "true"}, **self.auth).json()
        self.assertEqual([n["title"] for n in unread["results"]], ["Mine"])

    def test_search_matches_title_body_and_client(self):
        from django.urls import reverse

        from .models import Notification

        with platform_admin_context():
            Notification.objects.create(
                recipient=self.me,
                category="CARE_TASK",
                title="Intervention assigned",
                subject_label="Peter Doe",
                module="Care plan",
            )
            Notification.objects.create(
                recipient=self.other, category="CARE_TASK", title="x", subject_label="Peter Doe"
            )
        url = reverse("notification-list")
        found = self.client.get(url, {"q": "peter"}, **self.auth).json()["results"]
        # Only my own, even when another user's notice matches.
        self.assertEqual(
            [(n["subject_label"], n["module"]) for n in found], [("Peter Doe", "Care plan")]
        )

    def test_reading_a_notice_is_audited_once_and_never_another_users(self):
        from django.urls import reverse

        from apps.sysadmin_audit.models import AuditLogEntry

        from .models import Notification

        with platform_admin_context():
            mine = Notification.objects.get(recipient=self.me)
            theirs = Notification.objects.get(recipient=self.other)
        url = lambda n: reverse("notification-mark-read", args=[n.pk])  # noqa: E731
        self.assertEqual(self.client.post(url(theirs), **self.auth).status_code, 404)
        self.client.post(url(mine), **self.auth)
        self.client.post(url(mine), **self.auth)
        with platform_admin_context():
            entries = AuditLogEntry.objects.filter(
                model="notifications.notification", object_id=str(mine.pk)
            )
            reads = entries.filter(field_diff__event="NOTIFICATION_READ")
            self.assertEqual(reads.count(), 1)
            # The trail names the notice, never its text.
            self.assertNotIn("Mine", " ".join(str(e.field_diff) for e in entries))
            self.assertFalse(
                AuditLogEntry.objects.filter(
                    object_id=str(theirs.pk), field_diff__event="NOTIFICATION_READ"
                ).exists()
            )


class NoSmtpEmailBackendTests(TestCase):
    """production.py's no-SMTP fallback: nothing sent, nothing of the message logged."""

    def test_sends_nothing_and_never_logs_the_body_or_address(self):
        from django.core.mail import EmailMessage

        from .backends import NoSmtpEmailBackend

        message = EmailMessage(
            "Your sign-in code", "Your verification code is 123456.", to=["clinician@org.test"]
        )
        with self.assertLogs(level="WARNING") as captured:
            sent = NoSmtpEmailBackend().send_messages([message])
        self.assertEqual(sent, 0)
        logged = " ".join(captured.output)
        self.assertNotIn("123456", logged)
        self.assertNotIn("clinician@org.test", logged)
