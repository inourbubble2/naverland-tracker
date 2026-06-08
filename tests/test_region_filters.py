from urllib.parse import parse_qs, urlsplit

import pytest

from app.config import Settings
from app.crawler import (
    NaverLandCrawler,
    _haversine_km,
    _is_basement_or_first_floor,
    _parse_price_manwon,
)
from app.media import validate_image_url


def test_galwol_region_filter_query() -> None:
    crawler = NaverLandCrawler(Settings())
    query = parse_qs(
        urlsplit(crawler._build_region_articles_api_url(page=1)).query
    )

    assert query["cortarNo"] == ["1117010400"]
    assert query["tradeType"] == ["B1:B2"]
    assert query["priceMax"] == ["25000"]
    assert query["rentPriceMax"] == ["100"]


def test_korean_price_is_converted_to_manwon() -> None:
    assert _parse_price_manwon("1억 2,000") == 12000
    assert _parse_price_manwon("25,000") == 25000
    assert _parse_price_manwon("100") == 100


def test_image_proxy_only_accepts_naver_land_cdn() -> None:
    url = "https://landthumb-phinf.pstatic.net/example.jpg?type=m562"
    assert validate_image_url(url) == url

    with pytest.raises(ValueError):
        validate_image_url("https://example.com/image.jpg")


def test_default_search_targets_galwol_and_huam() -> None:
    settings = Settings()

    assert settings.search_region_codes == ["1117010400", "1117010100"]
    assert _haversine_km(37.5502, 126.9782, 37.5502, 126.9782) == 0


def test_listing_filter_enforces_area_price_and_floor_limits() -> None:
    crawler = NaverLandCrawler(Settings())
    valid = {
        "tradeTypeCode": "B2",
        "dealOrWarrantPrc": "1,000",
        "rentPrc": "70",
        "area2": 24,
        "floorInfo": "2/5",
    }

    assert crawler._matches_listing_filters(valid) is True
    assert crawler._matches_listing_filters({**valid, "area2": 23}) is False
    assert crawler._matches_listing_filters(
        {**valid, "dealOrWarrantPrc": "300"}
    ) is False
    assert crawler._matches_listing_filters({**valid, "rentPrc": "20"}) is False
    assert crawler._matches_listing_filters({**valid, "floorInfo": "1/5"}) is False
    assert crawler._matches_listing_filters({**valid, "floorInfo": "B1/5"}) is False
    assert crawler._matches_listing_filters({**valid, "floorInfo": "저/5"}) is True


def test_jeonse_too_cheap_filter_and_floor_parser() -> None:
    crawler = NaverLandCrawler(Settings())
    article = {
        "tradeTypeCode": "B1",
        "dealOrWarrantPrc": "4,900",
        "area2": 30,
        "floorInfo": "3/5",
    }

    assert crawler._matches_listing_filters(article) is False
    assert _is_basement_or_first_floor({"floorInfo": "-1/4"}) is True
    assert _is_basement_or_first_floor({"floorInfo": "반지하1/4"}) is True
    assert _is_basement_or_first_floor({"floorInfo": "고/1"}) is True
    assert _is_basement_or_first_floor({"floorInfo": "2/4"}) is False
