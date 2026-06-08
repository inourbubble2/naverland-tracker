from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class PropertyListing(BaseModel):
    article_id: str
    complex_id: str
    complex_name: str
    building_name: str = ""
    trade_type_code: str
    trade_type_name: str
    price: str
    area_name: str = ""
    supply_area_m2: float | None = None
    exclusive_area_m2: float | None = None
    floor: str = ""
    direction: str = ""
    description: str = ""
    confirmed_date: str = ""
    realtor_name: str = ""
    realtor_phone: str = ""
    latitude: float | None = None
    longitude: float | None = None
    commute_minutes: int | None = None
    commute_distance_meters: int | None = None
    commute_checked_at: datetime | None = None
    source_url: str
    image_urls: list[str] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)

    @property
    def area_summary(self) -> str:
        values: list[str] = []
        if self.supply_area_m2 is not None:
            values.append(f"공급 {self.supply_area_m2:g}㎡")
        if self.exclusive_area_m2 is not None:
            values.append(f"전용 {self.exclusive_area_m2:g}㎡")
        return " / ".join(values) or self.area_name or "-"


class StoredProperty(PropertyListing):
    first_seen_at: datetime
    notified_at: datetime | None = None
    is_favorite: bool = False


class RunState(BaseModel):
    running: bool = False
    last_started_at: datetime | None = None
    last_completed_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None
    last_seen_count: int = 0
    last_commute_eligible_count: int = 0
    last_new_count: int = 0
    last_notified_count: int = 0
    last_baseline_count: int = 0
