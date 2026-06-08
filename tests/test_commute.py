from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.commute import CommuteError, TransitCommuteFilter
from app.config import Settings
from app.database import PropertyRepository
from app.models import PropertyListing


def make_listing(
    article_id: str,
    latitude: float,
    longitude: float,
) -> PropertyListing:
    return PropertyListing(
        article_id=article_id,
        complex_id="1117000000",
        complex_name="통근 테스트",
        trade_type_code="B2",
        trade_type_name="월세",
        price="1,000/70",
        latitude=latitude,
        longitude=longitude,
        source_url=f"https://new.land.naver.com/?articleNo={article_id}",
    )


@pytest.mark.asyncio
async def test_transit_filter_keeps_only_routes_within_30_minutes(
    tmp_path: Path,
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = json.loads(request.content)
        assert body["travelMode"] == "TRANSIT"
        assert body["destinations"][0]["waypoint"]["address"].endswith(
            "한강대로 372"
        )
        return httpx.Response(
            200,
            json=[
                {
                    "originIndex": 0,
                    "destinationIndex": 0,
                    "duration": "1741s",
                    "distanceMeters": 6200,
                    "condition": "ROUTE_EXISTS",
                    "status": {},
                },
                {
                    "originIndex": 1,
                    "destinationIndex": 0,
                    "duration": "1801s",
                    "distanceMeters": 7100,
                    "condition": "ROUTE_EXISTS",
                    "status": {},
                },
            ],
        )

    repository = PropertyRepository(tmp_path / "tracker.db")
    repository.initialize()
    settings = Settings(
        google_maps_api_key="test-key",
        region_codes=["1117000000"],
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    commute_filter = TransitCommuteFilter(settings, repository, client=client)
    listings = [
        make_listing("100", 37.54, 126.97),
        make_listing("200", 37.50, 126.95),
    ]

    eligible = await commute_filter.filter(listings)
    cached_eligible = await commute_filter.filter(listings)

    assert calls == 1
    assert [item.article_id for item in eligible] == ["100"]
    assert eligible[0].commute_minutes == 30
    assert eligible[0].commute_distance_meters == 6200
    assert cached_eligible[0].commute_minutes == 30
    await client.aclose()


@pytest.mark.asyncio
async def test_transit_filter_deduplicates_same_origin_coordinates(
    tmp_path: Path,
) -> None:
    origin_counts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        origin_counts.append(len(body["origins"]))
        return httpx.Response(
            200,
            json=[
                {
                    "originIndex": 0,
                    "destinationIndex": 0,
                    "duration": "1200s",
                    "distanceMeters": 4000,
                    "condition": "ROUTE_EXISTS",
                    "status": {},
                }
            ],
        )

    repository = PropertyRepository(tmp_path / "tracker.db")
    repository.initialize()
    settings = Settings(
        google_maps_api_key="test-key",
        region_codes=["1117000000"],
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    commute_filter = TransitCommuteFilter(settings, repository, client=client)

    eligible = await commute_filter.filter(
        [
            make_listing("100", 37.54, 126.97),
            make_listing("101", 37.54, 126.97),
        ]
    )

    assert origin_counts == [1]
    assert [item.commute_minutes for item in eligible] == [20, 20]
    await client.aclose()


@pytest.mark.asyncio
async def test_transit_filter_requires_google_api_key(tmp_path: Path) -> None:
    repository = PropertyRepository(tmp_path / "tracker.db")
    repository.initialize()
    commute_filter = TransitCommuteFilter(
        Settings(google_maps_api_key="", region_codes=["1117000000"]),
        repository,
    )

    with pytest.raises(CommuteError, match="GOOGLE_MAPS_API_KEY"):
        await commute_filter.filter(
            [make_listing("100", 37.54, 126.97)]
        )

    await commute_filter.close()
