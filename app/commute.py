from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable
from zoneinfo import ZoneInfo

import httpx

from app.config import Settings
from app.database import PropertyRepository
from app.models import PropertyListing

ROUTE_MATRIX_URL = (
    "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
)


class CommuteError(RuntimeError):
    pass


@dataclass(frozen=True)
class CommuteEstimate:
    minutes: int | None
    distance_meters: int | None
    checked_at: datetime


class TransitCommuteFilter:
    def __init__(
        self,
        settings: Settings,
        repository: PropertyRepository,
        client: httpx.AsyncClient | None = None,
    ):
        self.settings = settings
        self.repository = repository
        self.timezone = ZoneInfo(settings.timezone)
        self.client = client or httpx.AsyncClient(timeout=45)
        self._owns_client = client is None

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    def ensure_configured(self) -> None:
        if not self.settings.google_maps_api_key:
            raise CommuteError(
                "GOOGLE_MAPS_API_KEY is required for the 30-minute transit filter"
            )

    async def filter(
        self,
        listings: Iterable[PropertyListing],
    ) -> list[PropertyListing]:
        evaluated = await self.evaluate(listings)
        return [
            listing
            for listing in evaluated
            if listing.commute_minutes is not None
            and listing.commute_minutes <= self.settings.commute_max_minutes
        ]

    async def evaluate(
        self,
        listings: Iterable[PropertyListing],
    ) -> list[PropertyListing]:
        items = [
            listing
            for listing in listings
            if listing.latitude not in (None, 0)
            and listing.longitude not in (None, 0)
        ]
        if not items:
            return []
        self.ensure_configured()

        cache_keys = {
            listing.article_id: self._cache_key(listing)
            for listing in items
        }
        cached = self.repository.get_commute_cache(
            cache_keys.values(),
            max_age_days=self.settings.commute_cache_days,
        )
        pending_by_key = {
            cache_keys[listing.article_id]: listing
            for listing in items
            if cache_keys[listing.article_id] not in cached
        }
        pending = list(pending_by_key.items())

        for start in range(0, len(pending), 100):
            batch = pending[start : start + 100]
            estimates = await self._fetch_matrix(
                [listing for _, listing in batch]
            )
            for (cache_key, _), estimate in zip(batch, estimates, strict=True):
                cached[cache_key] = estimate
                self.repository.set_commute_cache(
                    cache_key=cache_key,
                    minutes=estimate.minutes,
                    distance_meters=estimate.distance_meters,
                    checked_at=estimate.checked_at,
                )

        evaluated: list[PropertyListing] = []
        for listing in items:
            estimate = cached[cache_keys[listing.article_id]]
            evaluated.append(
                listing.model_copy(
                    update={
                        "commute_minutes": estimate.minutes,
                        "commute_distance_meters": estimate.distance_meters,
                        "commute_checked_at": estimate.checked_at,
                    }
                )
            )
        return evaluated

    async def _fetch_matrix(
        self,
        listings: list[PropertyListing],
    ) -> list[CommuteEstimate]:
        checked_at = datetime.now(self.timezone)
        body = {
            "origins": [
                {
                    "waypoint": {
                        "location": {
                            "latLng": {
                                "latitude": listing.latitude,
                                "longitude": listing.longitude,
                            }
                        }
                    }
                }
                for listing in listings
            ],
            "destinations": [
                {
                    "waypoint": {
                        "address": self.settings.commute_destination_address,
                    }
                }
            ],
            "travelMode": "TRANSIT",
            "arrivalTime": self._next_weekday_arrival().isoformat(),
            "languageCode": "ko",
            "regionCode": "kr",
        }
        response = await self.client.post(
            ROUTE_MATRIX_URL,
            json=body,
            headers={
                "Content-Type": "application/json",
                "X-Goog-Api-Key": self.settings.google_maps_api_key,
                "X-Goog-FieldMask": (
                    "originIndex,destinationIndex,duration,distanceMeters,"
                    "status,condition"
                ),
            },
        )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise CommuteError(
                f"Google Routes API returned HTTP {response.status_code}: "
                f"{response.text[:500]}"
            ) from exc

        payload = response.json()
        if not isinstance(payload, list):
            raise CommuteError("Google Routes API returned an invalid matrix response")

        results = [
            CommuteEstimate(None, None, checked_at)
            for _ in listings
        ]
        for element in payload:
            if not isinstance(element, dict):
                continue
            index = element.get("originIndex")
            if not isinstance(index, int) or not 0 <= index < len(results):
                continue
            if element.get("condition") != "ROUTE_EXISTS":
                continue
            seconds = _duration_seconds(element.get("duration"))
            if seconds is None:
                continue
            distance = element.get("distanceMeters")
            results[index] = CommuteEstimate(
                minutes=math.ceil(seconds / 60),
                distance_meters=distance if isinstance(distance, int) else None,
                checked_at=checked_at,
            )
        return results

    def _next_weekday_arrival(self) -> datetime:
        now = datetime.now(self.timezone)
        arrival = now.replace(
            hour=self.settings.commute_arrival_hour,
            minute=0,
            second=0,
            microsecond=0,
        )
        if arrival <= now:
            arrival += timedelta(days=1)
        while arrival.weekday() >= 5:
            arrival += timedelta(days=1)
        return arrival

    def _cache_key(self, listing: PropertyListing) -> str:
        source = json.dumps(
            {
                "latitude": round(float(listing.latitude), 5),
                "longitude": round(float(listing.longitude), 5),
                "destination": self.settings.commute_destination_address,
                "arrival_hour": self.settings.commute_arrival_hour,
                "mode": "TRANSIT",
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(source.encode()).hexdigest()


def _duration_seconds(value: object) -> int | None:
    text = str(value or "")
    if not text.endswith("s"):
        return None
    try:
        return math.ceil(float(text[:-1]))
    except ValueError:
        return None
