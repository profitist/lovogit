import json
import unittest

import httpx
from parcelwatch.carrier import CarrierGateway
from parcelwatch.health import check_carrier
from parcelwatch.notifications import WebhookNotifier
from parcelwatch.proxy_pool import describe_proxy_pool
from parcelwatch.service import DeliveryMonitor
from parcelwatch.settings import DeliverySettings


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_changed_status_sends_webhook(self):
        events = []

        def respond(request):
            if request.method == "POST":
                events.append(json.loads(request.content))
                return httpx.Response(204)
            self.assertEqual(request.url.path, "/parcels/PARCEL-42")
            return httpx.Response(
                200, json={"status": "delivered", "updated_at": "2026-12-01T10:00:00Z"}
            )

        settings = DeliverySettings()
        transport = httpx.MockTransport(respond)
        monitor = DeliveryMonitor(
            CarrierGateway(settings, transport=transport),
            WebhookNotifier(settings, transport=transport),
        )
        parcel = await monitor.refresh("PARCEL-42", "in_transit")
        self.assertEqual(parcel.status, "delivered")
        self.assertEqual(events, [{"tracking_id": "PARCEL-42", "status": "delivered"}])

    async def test_unchanged_status_does_not_send_webhook(self):
        def respond(request):
            self.assertEqual(request.method, "GET")
            return httpx.Response(
                200, json={"status": "in_transit", "updated_at": "2026-12-01T10:00:00Z"}
            )

        settings = DeliverySettings()
        transport = httpx.MockTransport(respond)
        monitor = DeliveryMonitor(
            CarrierGateway(settings, transport=transport),
            WebhookNotifier(settings, transport=transport),
        )
        parcel = await monitor.refresh("PARCEL-42", "in_transit")
        self.assertEqual(parcel.status, "in_transit")


class CarrierTests(unittest.TestCase):
    def test_api_error_is_not_reported_as_delivered(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(503))
        with self.assertRaises(httpx.HTTPStatusError):
            CarrierGateway(DeliverySettings(), transport=transport).track("PARCEL-42")

    def test_unknown_status_is_rejected(self):
        transport = httpx.MockTransport(
            lambda request: httpx.Response(
                200, json={"status": "unknown", "updated_at": "2026-12-01T10:00:00Z"}
            )
        )
        with self.assertRaisesRegex(ValueError, "PARCEL-42"):
            CarrierGateway(DeliverySettings(), transport=transport).track("PARCEL-42")

    def test_healthcheck_uses_supported_proxy_argument(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(200))
        self.assertTrue(check_carrier(DeliverySettings(), transport=transport))

    def test_proxy_pool_is_not_an_httpx_constructor_argument(self):
        self.assertEqual(
            describe_proxy_pool(("http://proxy:8080",)), "Configured proxies: 1"
        )
