import asyncio
import json

import httpx

from parcelwatch.carrier import CarrierGateway
from parcelwatch.notifications import WebhookNotifier
from parcelwatch.service import DeliveryMonitor
from parcelwatch.settings import DeliverySettings


async def main():
    events = []

    def respond(request):
        if request.method == "POST":
            events.append(json.loads(request.content))
            return httpx.Response(204)
        return httpx.Response(
            200, json={"status": "delivered", "updated_at": "2026-12-01T10:00:00Z"}
        )

    transport = httpx.MockTransport(respond)
    settings = DeliverySettings()
    monitor = DeliveryMonitor(
        CarrierGateway(settings, transport=transport),
        WebhookNotifier(settings, transport=transport),
    )
    parcel = await monitor.refresh("PARCEL-42", "in_transit")
    print("Offline demo: carrier API and webhook use MockTransport")
    print(
        json.dumps(
            {
                "tracking_id": parcel.tracking_id,
                "status": parcel.status,
                "webhooks": events,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
