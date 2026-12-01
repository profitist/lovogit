from dataclasses import dataclass


@dataclass(frozen=True)
class DeliverySettings:
    carrier_url: str = "https://carrier.example.invalid"
    webhook_url: str = "https://shop.example.invalid/hooks/delivery"
    proxy_url: str | None = None
    timeout: float = 10.0
