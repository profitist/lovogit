from dataclasses import dataclass


@dataclass(frozen=True)
class ParcelStatus:
    tracking_id: str
    status: str
    updated_at: str
