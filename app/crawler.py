from __future__ import annotations

import json
import logging
import random
import re
import time
from math import asin, cos, radians, sin, sqrt
from typing import Any
from urllib.parse import urlencode

from seleniumbase import SB

from app.config import Settings
from app.models import PropertyListing

logger = logging.getLogger(__name__)

NAVER_BASE_URL = "https://new.land.naver.com"
SQUARE_METERS_PER_PYEONG = 3.305785

AUTH_CAPTURE_SCRIPT = r"""
(() => {
  const capture = (name, value) => {
    if (String(name).toLowerCase() === "authorization" && value) {
      window.__NAVERLAND_AUTH_TOKEN__ = String(value);
    }
  };

  const originalSetRequestHeader = XMLHttpRequest.prototype.setRequestHeader;
  XMLHttpRequest.prototype.setRequestHeader = function(name, value) {
    capture(name, value);
    return originalSetRequestHeader.call(this, name, value);
  };

  const originalFetch = window.fetch;
  window.fetch = function(input, init) {
    const headers = init && init.headers;
    if (headers) {
      if (headers instanceof Headers) {
        capture("authorization", headers.get("authorization"));
      } else {
        capture(
          "authorization",
          headers.authorization || headers.Authorization
        );
      }
    }
    return originalFetch.apply(this, arguments);
  };
})();
"""

FETCH_JSON_SCRIPT = r"""
const url = arguments[0];
const authToken = arguments[1];
const done = arguments[arguments.length - 1];

fetch(url, {
  credentials: "include",
  headers: {
    "Accept": "application/json",
    "Authorization": authToken
  }
})
  .then(async (response) => {
    const text = await response.text();
    done({ok: response.ok, status: response.status, text});
  })
  .catch((error) => done({ok: false, status: 0, text: String(error)}));
"""


class CrawlError(RuntimeError):
    pass


class NaverLandCrawler:
    def __init__(self, settings: Settings):
        self.settings = settings

    def crawl(self, limit: int | None = None) -> list[PropertyListing]:
        listings: list[PropertyListing] = []

        # Headed UC mode is intentional. Naver frequently rejects ordinary headless sessions.
        with SB(uc=True, headless2=False) as sb:
            sb.driver.set_script_timeout(40)
            self._install_auth_capture(sb)

            if self.settings.search_region_codes:
                for region_code in self.settings.search_region_codes:
                    remaining = (
                        None if limit is None else max(limit - len(listings), 0)
                    )
                    if remaining == 0:
                        break
                    listings.extend(
                        self._crawl_region(
                            sb=sb,
                            region_code=region_code,
                            limit=remaining,
                        )
                    )
            else:
                for complex_id in self.settings.complex_ids:
                    for trade_type in self.settings.trade_types:
                        remaining = (
                            None if limit is None else max(limit - len(listings), 0)
                        )
                        if remaining == 0:
                            return self._deduplicate_and_sort(listings)

                        listings.extend(
                            self._crawl_complex(
                                sb=sb,
                                complex_id=complex_id,
                                trade_type=trade_type,
                                limit=remaining,
                            )
                        )

        return self._deduplicate_and_sort(listings, limit=limit)

    def _crawl_region(
        self,
        sb: Any,
        region_code: str,
        limit: int | None,
    ) -> list[PropertyListing]:
        real_estate_types = ":".join(self.settings.real_estate_types)
        trade_types = ":".join(self.settings.trade_types)
        page_url = (
            f"{NAVER_BASE_URL}/houses?"
            + urlencode(
                {
                    "ms": (
                        f"{self.settings.region_center_lat},"
                        f"{self.settings.region_center_lon},16"
                    ),
                    "a": real_estate_types,
                    "b": trade_types,
                    "e": "RETAIL",
                }
            )
        )
        logger.info(
            "Opening Naver Land region=%s trade_types=%s",
            self.settings.region_name,
            trade_types,
        )
        token = self._open_page_and_get_token(sb, page_url)
        collected: list[PropertyListing] = []

        for page in range(1, self.settings.max_pages + 1):
            api_url = self._build_region_articles_api_url(page, region_code)
            payload = self._browser_fetch_json(sb, api_url, token)
            articles = payload.get("articleList") or []

            for article in articles:
                if not self._matches_listing_filters(article):
                    continue
                if not self._within_commute_prefilter(article):
                    continue
                detail = self._fetch_article_detail(
                    sb=sb,
                    token=token,
                    article=article,
                )
                collected.append(
                    self._parse_listing(
                        target_id=region_code,
                        article=article,
                        source_url=self._build_region_source_url(article),
                        detail=detail,
                    )
                )
                if limit is not None and len(collected) >= limit:
                    return collected
                if len(collected) >= self.settings.max_listings_per_complex:
                    return collected

            if not payload.get("isMoreData") or not articles:
                break
            self._human_pause()

        return collected

    def _matches_price_limits(self, article: dict[str, Any]) -> bool:
        deposit = _parse_price_manwon(article.get("dealOrWarrantPrc"))
        if deposit is None or deposit > self.settings.max_deposit_manwon:
            return False

        trade_type = article.get("tradeTypeCode")
        if trade_type == "B1":
            return deposit >= self.settings.min_jeonse_deposit_manwon

        if trade_type == "B2":
            monthly_rent = _parse_price_manwon(article.get("rentPrc"))
            if (
                monthly_rent is None
                or monthly_rent > self.settings.max_monthly_rent_manwon
                or monthly_rent < self.settings.min_monthly_rent_manwon
                or deposit < self.settings.min_monthly_deposit_manwon
            ):
                return False
        return True

    def _matches_listing_filters(self, article: dict[str, Any]) -> bool:
        if not self._matches_price_limits(article):
            return False
        exclusive_area = _to_float(article.get("area2"))
        minimum_area = (
            self.settings.min_exclusive_pyeong * SQUARE_METERS_PER_PYEONG
        )
        if exclusive_area is None or exclusive_area < minimum_area:
            return False
        if (
            self.settings.exclude_basement_and_first_floor
            and _is_basement_or_first_floor(article)
        ):
            return False
        return True

    def _within_commute_prefilter(self, article: dict[str, Any]) -> bool:
        latitude = _to_float(article.get("latitude"))
        longitude = _to_float(article.get("longitude"))
        if latitude is None or longitude is None or latitude == 0 or longitude == 0:
            return False
        distance = _haversine_km(
            latitude,
            longitude,
            self.settings.region_center_lat,
            self.settings.region_center_lon,
        )
        return distance <= self.settings.commute_prefilter_radius_km

    def _crawl_complex(
        self,
        sb: Any,
        complex_id: str,
        trade_type: str,
        limit: int | None,
    ) -> list[PropertyListing]:
        page_url = (
            f"{NAVER_BASE_URL}/complexes/{complex_id}"
            f"?a=APT&b={trade_type}&e=RETAIL"
        )
        logger.info(
            "Opening Naver Land complex=%s trade_type=%s",
            complex_id,
            trade_type,
        )
        token = self._open_page_and_get_token(sb, page_url)
        collected: list[PropertyListing] = []

        for page in range(1, self.settings.max_pages + 1):
            api_url = self._build_complex_articles_api_url(
                complex_id,
                trade_type,
                page,
            )
            payload = self._browser_fetch_json(sb, api_url, token)
            articles = payload.get("articleList") or []

            for article in articles:
                if not self._matches_listing_filters(article):
                    continue
                article_id = str(article["articleNo"])
                detail = self._fetch_article_detail(
                    sb=sb,
                    token=token,
                    article=article,
                    complex_id=complex_id,
                )
                source_url = (
                    f"{NAVER_BASE_URL}/complexes/{complex_id}"
                    f"?a=APT&b={trade_type}&e=RETAIL&articleNo={article_id}"
                )
                collected.append(
                    self._parse_listing(
                        complex_id,
                        article,
                        source_url,
                        detail=detail,
                    )
                )
                if limit is not None and len(collected) >= limit:
                    return collected
                if len(collected) >= self.settings.max_listings_per_complex:
                    return collected

            if not payload.get("isMoreData") or not articles:
                break
            self._human_pause()

        return collected

    def _open_page_and_get_token(self, sb: Any, page_url: str) -> str:
        last_error: Exception | None = None
        for attempt in range(1, 4):
            try:
                reconnect_time = random.uniform(2.5, 4.5)
                sb.driver.uc_open_with_reconnect(
                    page_url,
                    reconnect_time=reconnect_time,
                )
                sb.wait_for_element(".list_panel", timeout=35)
                self._human_pause()

                try:
                    return self._wait_for_auth_token(sb, timeout=3)
                except CrawlError:
                    # uc_open_with_reconnect may recreate its target and drop
                    # pre-navigation CDP scripts. Reinstall on the stable target.
                    self._install_auth_capture(sb)
                    sb.driver.refresh()
                    sb.wait_for_element(".list_panel", timeout=35)
                    self._human_pause()
                    return self._wait_for_auth_token(sb)
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "Naver page or auth load failed attempt=%d/3 url=%s",
                    attempt,
                    page_url,
                )
                if attempt < 3:
                    time.sleep(random.uniform(2, 4))
        raise CrawlError(
            "Naver page and authorization failed after 3 attempts"
        ) from last_error

    def _fetch_article_detail(
        self,
        sb: Any,
        token: str,
        article: dict[str, Any],
        complex_id: str = "",
    ) -> dict[str, Any]:
        article_id = str(article["articleNo"])
        detail_url = (
            f"{NAVER_BASE_URL}/api/articles/{article_id}?"
            + urlencode({"complexNo": complex_id})
        )
        try:
            return self._browser_fetch_json(sb, detail_url, token)
        except Exception:
            logger.warning(
                "Failed to fetch details for article=%s",
                article_id,
                exc_info=True,
            )
            return {}

    def _wait_for_auth_token(self, sb: Any, timeout: float = 20) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            token = sb.execute_script(
                "return window.__NAVERLAND_AUTH_TOKEN__ || null;"
            )
            if isinstance(token, str) and token.startswith("Bearer "):
                return token
            time.sleep(0.25)
        raise CrawlError("Naver authorization token was not captured from the UC browser")

    @staticmethod
    def _install_auth_capture(sb: Any) -> None:
        sb.driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {"source": AUTH_CAPTURE_SCRIPT},
        )

    def _browser_fetch_json(
        self,
        sb: Any,
        api_url: str,
        token: str,
    ) -> dict[str, Any]:
        result = sb.driver.execute_async_script(FETCH_JSON_SCRIPT, api_url, token)
        if not isinstance(result, dict):
            raise CrawlError(f"Unexpected browser response for {api_url}")

        status = result.get("status")
        text = result.get("text", "")
        if not result.get("ok"):
            raise CrawlError(f"Naver API returned HTTP {status}: {text[:300]}")

        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise CrawlError("Naver API returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise CrawlError("Naver API JSON root was not an object")
        return payload

    @staticmethod
    def _build_complex_articles_api_url(
        complex_id: str,
        trade_type: str,
        page: int,
    ) -> str:
        params = {
            "realEstateType": "APT",
            "tradeType": trade_type,
            "tag": "::::::::",
            "rentPriceMin": 0,
            "rentPriceMax": 900000000,
            "priceMin": 0,
            "priceMax": 900000000,
            "areaMin": 0,
            "areaMax": 900000000,
            "oldBuildYears": "",
            "recentlyBuildYears": "",
            "minHouseHoldCount": "",
            "maxHouseHoldCount": "",
            "showArticle": "false",
            "sameAddressGroup": "false",
            "minMaintenanceCost": "",
            "maxMaintenanceCost": "",
            "priceType": "RETAIL",
            "directions": "",
            "page": page,
            "buildingNos": "",
            "areaNos": "",
            "type": "list",
            "order": "date",
        }
        return (
            f"{NAVER_BASE_URL}/api/articles/complex/{complex_id}?"
            f"{urlencode(params)}"
        )

    def _build_region_articles_api_url(
        self,
        page: int,
        region_code: str | None = None,
    ) -> str:
        params = self._common_article_params(page)
        params.update(
            {
                "cortarNo": region_code or self.settings.region_code,
                "realEstateType": ":".join(self.settings.real_estate_types),
                "tradeType": ":".join(self.settings.trade_types),
                "rentPriceMax": self.settings.max_monthly_rent_manwon,
                "priceMax": self.settings.max_deposit_manwon,
            }
        )
        return f"{NAVER_BASE_URL}/api/articles?{urlencode(params)}"

    @staticmethod
    def _common_article_params(page: int) -> dict[str, Any]:
        return {
            "order": "date",
            "tag": "::::::::",
            "rentPriceMin": 0,
            "rentPriceMax": 900000000,
            "priceMin": 0,
            "priceMax": 900000000,
            "areaMin": 0,
            "areaMax": 900000000,
            "oldBuildYears": "",
            "recentlyBuildYears": "",
            "minHouseHoldCount": "",
            "maxHouseHoldCount": "",
            "showArticle": "false",
            "sameAddressGroup": "false",
            "minMaintenanceCost": "",
            "maxMaintenanceCost": "",
            "priceType": "RETAIL",
            "directions": "",
            "page": page,
        }

    def _build_region_source_url(self, article: dict[str, Any]) -> str:
        return (
            f"{NAVER_BASE_URL}/houses?"
            + urlencode(
                {
                    "ms": (
                        f"{self.settings.region_center_lat},"
                        f"{self.settings.region_center_lon},16"
                    ),
                    "a": ":".join(self.settings.real_estate_types),
                    "b": ":".join(self.settings.trade_types),
                    "e": "RETAIL",
                    "articleNo": str(article["articleNo"]),
                }
            )
        )

    @staticmethod
    def _parse_listing(
        target_id: str,
        article: dict[str, Any],
        source_url: str,
        image_urls: list[str] | None = None,
        detail: dict[str, Any] | None = None,
    ) -> PropertyListing:
        detail = detail or {}
        article_id = str(article["articleNo"])
        trade_type = str(article.get("tradeTypeCode") or "")
        deposit = str(article.get("dealOrWarrantPrc") or "")
        monthly_rent = str(article.get("rentPrc") or "")
        complex_name = str(article.get("articleName") or "")
        building_name = str(article.get("buildingName") or "")
        if building_name == complex_name:
            building_name = ""
        price = (
            f"{deposit}/{monthly_rent}"
            if trade_type == "B2" and monthly_rent
            else deposit
        )

        return PropertyListing(
            article_id=article_id,
            complex_id=str(article.get("complexNo") or target_id),
            complex_name=complex_name,
            building_name=building_name,
            trade_type_code=trade_type,
            trade_type_name=str(article.get("tradeTypeName") or ""),
            price=price,
            area_name=str(article.get("areaName") or ""),
            supply_area_m2=_to_float(article.get("area1")),
            exclusive_area_m2=_to_float(article.get("area2")),
            floor=str(article.get("floorInfo") or ""),
            direction=str(article.get("direction") or ""),
            description=_detail_description(detail, article),
            confirmed_date=str(article.get("articleConfirmYmd") or ""),
            realtor_name=_realtor_name(detail, article),
            realtor_phone=_extract_010_phone(detail),
            latitude=_to_float(article.get("latitude")),
            longitude=_to_float(article.get("longitude")),
            source_url=source_url,
            image_urls=(
                image_urls
                or _detail_image_urls(detail)
                or _representative_image_urls(article)
            ),
            raw={**article, "_detail": detail} if detail else article,
        )

    def _human_pause(self) -> None:
        time.sleep(
            random.uniform(
                self.settings.crawler_sleep_min_seconds,
                self.settings.crawler_sleep_max_seconds,
            )
        )

    @staticmethod
    def _deduplicate_and_sort(
        listings: list[PropertyListing],
        limit: int | None = None,
    ) -> list[PropertyListing]:
        unique = {listing.article_id: listing for listing in listings}
        ordered = sorted(
            unique.values(),
            key=lambda item: (item.confirmed_date, int(item.article_id)),
            reverse=True,
        )
        return ordered if limit is None else ordered[:limit]


def _to_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_price_manwon(value: Any) -> int | None:
    if value in (None, ""):
        return None
    normalized = str(value).replace(",", "").replace(" ", "")
    match = re.fullmatch(r"(?:(\d+)억)?(\d+)?", normalized)
    if not match:
        return None
    eok = int(match.group(1) or 0)
    manwon = int(match.group(2) or 0)
    return eok * 10000 + manwon


def _normalize_image_url(value: Any) -> str:
    if not value:
        return ""
    path = str(value)
    if path.startswith(("http://", "https://")):
        return path
    return f"https://landthumb-phinf.pstatic.net/{path.lstrip('/')}?type=m562"


def _representative_image_urls(article: dict[str, Any]) -> list[str]:
    url = _normalize_image_url(article.get("representativeImgUrl"))
    return [url] if url else []


def _detail_image_urls(detail: dict[str, Any]) -> list[str]:
    photos = detail.get("articlePhotos") or []
    urls = [
        _normalize_image_url(photo.get("imageSrc"))
        for photo in photos
        if isinstance(photo, dict)
    ]
    return list(dict.fromkeys(url for url in urls if url))


def _detail_description(
    detail: dict[str, Any],
    article: dict[str, Any],
) -> str:
    article_detail = detail.get("articleDetail")
    if not isinstance(article_detail, dict):
        article_detail = {}
    for value in (
        article_detail.get("detailDescription"),
        article_detail.get("articleFeatureDescription"),
        article.get("articleFeatureDesc"),
    ):
        description = str(value or "").strip()
        if description:
            return description
    return ""


def _realtor_name(
    detail: dict[str, Any],
    article: dict[str, Any],
) -> str:
    realtor = detail.get("articleRealtor")
    if isinstance(realtor, dict) and realtor.get("realtorName"):
        return str(realtor["realtorName"]).strip()
    return str(article.get("realtorName") or "").strip()


def _extract_010_phone(detail: dict[str, Any]) -> str:
    realtor = detail.get("articleRealtor")
    if not isinstance(realtor, dict):
        return ""
    for key in ("cellPhoneNo", "representativeTelNo"):
        digits = re.sub(r"\D", "", str(realtor.get(key) or ""))
        if len(digits) == 11 and digits.startswith("010"):
            return f"{digits[:3]}-{digits[3:7]}-{digits[7:]}"
    return ""


def _haversine_km(
    latitude_a: float,
    longitude_a: float,
    latitude_b: float,
    longitude_b: float,
) -> float:
    earth_radius_km = 6371.0088
    lat_a = radians(latitude_a)
    lat_b = radians(latitude_b)
    delta_lat = lat_b - lat_a
    delta_lon = radians(longitude_b - longitude_a)
    value = (
        sin(delta_lat / 2) ** 2
        + cos(lat_a) * cos(lat_b) * sin(delta_lon / 2) ** 2
    )
    return 2 * earth_radius_km * asin(sqrt(value))


def _is_basement_or_first_floor(article: dict[str, Any]) -> bool:
    floor = str(article.get("floorInfo") or "").strip().upper()
    floor_parts = floor.split("/", 1)
    current_floor = floor_parts[0].strip()
    if current_floor == "1":
        return True
    if len(floor_parts) == 2 and floor_parts[1].strip() == "1":
        return True
    if re.fullmatch(r"(?:B|지하|반지하|지)?-?\d+", current_floor):
        if current_floor.startswith(("B", "지하", "반지하", "지", "-")):
            return True
    tags = article.get("tagList")
    if isinstance(tags, list) and "1층" in {str(tag).strip() for tag in tags}:
        return True
    return False
