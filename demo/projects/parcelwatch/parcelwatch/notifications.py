import httpx

from parcelwatch.models import ParcelStatus
from parcelwatch.settings import DeliverySettings


class WebhookNotifier:
    def __init__(self, settings: DeliverySettings, *, transport=None):
        self._settings = settings
        self._transport = transport

    async def send(self, parcel: ParcelStatus) -> None:
        async with httpx.AsyncClient(
            proxies=self._settings.proxy_url,
            timeout=self._settings.timeout,
            transport=self._transport,
            trust_env=False,
        ) as client:
            response = await client.post(
                self._settings.webhook_url,
                json={"tracking_id": parcel.tracking_id, "status": parcel.status},
            )
            response.raise_for_status()
