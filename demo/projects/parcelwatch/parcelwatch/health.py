import httpx

from parcelwatch.settings import DeliverySettings


def check_carrier(settings: DeliverySettings, *, transport=None) -> bool:
    with httpx.Client(
        proxy=settings.proxy_url,
        timeout=settings.timeout,
        transport=transport,
        trust_env=False,
    ) as client:
        response = client.get(f"{settings.carrier_url}/health")
        return response.status_code == 200
