from httpx import Client as CarrierHttpClient

from parcelwatch.models import ParcelStatus
from parcelwatch.settings import DeliverySettings


class CarrierGateway:
    def __init__(self, settings: DeliverySettings, *, transport=None):
        self._settings = settings
        self._transport = transport

    def track(self, tracking_id: str) -> ParcelStatus:
        with CarrierHttpClient(
            base_url=self._settings.carrier_url,
            proxies=self._settings.proxy_url,
            timeout=self._settings.timeout,
            transport=self._transport,
            trust_env=False,
        ) as client:
            response = client.get(f"/parcels/{tracking_id}")
            response.raise_for_status()
            data = response.json()
        if data.get("status") not in {"created", "in_transit", "delivered"}:
            raise ValueError(f"Unknown carrier status for parcel {tracking_id}")
        return ParcelStatus(tracking_id, data["status"], data["updated_at"])
