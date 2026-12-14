"""get_client_ip trusts only the X-Forwarded-For entries our own proxies appended."""

from django.test import RequestFactory, SimpleTestCase, override_settings

from .middleware import get_client_ip


class ClientIpTests(SimpleTestCase):
    def ip(self, xff=None):
        meta = {"REMOTE_ADDR": "10.0.0.9"}
        if xff is not None:
            meta["HTTP_X_FORWARDED_FOR"] = xff
        return get_client_ip(RequestFactory().get("/", **meta))

    @override_settings(TRUSTED_PROXY_COUNT=1)
    def test_a_client_supplied_entry_is_ignored(self):
        self.assertEqual(self.ip("6.6.6.6, 41.90.1.2"), "41.90.1.2")

    @override_settings(TRUSTED_PROXY_COUNT=2)
    def test_two_proxies_take_the_second_entry_from_the_right(self):
        self.assertEqual(self.ip("6.6.6.6, 41.90.1.2, 10.0.0.5"), "41.90.1.2")

    @override_settings(TRUSTED_PROXY_COUNT=2)
    def test_fewer_entries_than_proxies_uses_the_leftmost(self):
        self.assertEqual(self.ip("41.90.1.2"), "41.90.1.2")

    def test_no_header_falls_back_to_remote_addr(self):
        self.assertEqual(self.ip(), "10.0.0.9")


class ApiThrottleTests(SimpleTestCase):
    """DHA gap G19: every API view is throttled, keyed on the real client address."""

    def test_every_view_has_a_default_throttle(self):
        from rest_framework.settings import api_settings
        from rest_framework.throttling import AnonRateThrottle, UserRateThrottle

        self.assertEqual(
            list(api_settings.DEFAULT_THROTTLE_CLASSES), [AnonRateThrottle, UserRateThrottle]
        )

    def test_throttle_ignores_a_client_supplied_forwarded_entry(self):
        from rest_framework.throttling import AnonRateThrottle

        request = RequestFactory().get(
            "/", REMOTE_ADDR="10.0.0.9", HTTP_X_FORWARDED_FOR="6.6.6.6, 41.90.1.2"
        )
        self.assertEqual(AnonRateThrottle().get_ident(request), "41.90.1.2")

    def test_anonymous_requests_past_the_rate_are_refused(self):
        from unittest import mock

        from django.core.cache import cache
        from rest_framework.permissions import AllowAny
        from rest_framework.response import Response
        from rest_framework.throttling import SimpleRateThrottle
        from rest_framework.views import APIView

        class Ping(APIView):
            authentication_classes = []
            permission_classes = [AllowAny]

            def get(self, request):
                return Response({})

        cache.clear()
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {"anon": "2/min"}):
            codes = [Ping.as_view()(RequestFactory().get("/")).status_code for _ in range(3)]
        cache.clear()
        self.assertEqual(codes, [200, 200, 429])
