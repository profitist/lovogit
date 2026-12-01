import asyncio

from parcelwatch.carrier import CarrierGateway
from parcelwatch.models import ParcelStatus
from parcelwatch.notifications import WebhookNotifier


class DeliveryMonitor:
    def __init__(self, carrier: CarrierGateway, notifier: WebhookNotifier):
        self._carrier = carrier
        self._notifier = notifier

    async def refresh(self, tracking_id: str, previous_status: str) -> ParcelStatus:
        parcel = await asyncio.to_thread(self._carrier.track, tracking_id)
        if parcel.status != previous_status:
            await self._notifier.send(parcel)
        return parcel
