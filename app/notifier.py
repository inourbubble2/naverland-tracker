from __future__ import annotations

import json
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from app.models import PropertyListing


class DiscordNotificationError(RuntimeError):
    pass


class DiscordNotifier:
    def __init__(self, webhook_url: str, timeout: float = 20):
        self.webhook_url = webhook_url.strip()
        self.client = httpx.AsyncClient(timeout=timeout)

    async def close(self) -> None:
        await self.client.aclose()

    async def send_listing(self, listing: PropertyListing) -> None:
        if not self.webhook_url:
            raise DiscordNotificationError("DISCORD_WEBHOOK_URL is not configured")

        images = await self._download_images(listing.image_urls)
        if not images:
            response = await self.client.post(
                _with_webhook_query(self.webhook_url),
                json=build_discord_payload(listing),
            )
            self._raise_for_webhook_error(response)
            return

        for batch_index, start in enumerate(range(0, len(images), 10)):
            batch = images[start : start + 10]
            filenames = [
                _image_filename(content_type, start + index + 1)
                for index, (_, content_type) in enumerate(batch)
            ]
            payload = build_discord_payload(
                listing,
                attachment_filenames=filenames,
                photo_start=start + 1,
                photo_total=len(images),
                include_details=batch_index == 0,
            )
            files = {
                f"files[{index}]": (
                    filenames[index],
                    content,
                    content_type,
                )
                for index, (content, content_type) in enumerate(batch)
            }
            response = await self.client.post(
                _with_webhook_query(self.webhook_url),
                data={"payload_json": json.dumps(payload, ensure_ascii=False)},
                files=files,
            )
            self._raise_for_webhook_error(response)

    @staticmethod
    def _raise_for_webhook_error(response: httpx.Response) -> None:
        if response.status_code not in {200, 204}:
            raise DiscordNotificationError(
                f"Discord webhook returned HTTP {response.status_code}: "
                f"{response.text[:500]}"
            )

    async def _download_images(
        self,
        image_urls: list[str],
    ) -> list[tuple[bytes, str]]:
        images: list[tuple[bytes, str]] = []
        for image_url in image_urls:
            image = await self._download_image(image_url)
            if image is not None:
                images.append(image)
        return images

    async def _download_image(
        self,
        image_url: str,
    ) -> tuple[bytes, str] | None:
        try:
            response = await self.client.get(
                image_url,
                headers={
                    "Referer": "https://new.land.naver.com/",
                    "User-Agent": "Mozilla/5.0",
                },
            )
            response.raise_for_status()
        except httpx.HTTPError:
            return None

        content_type = response.headers.get("content-type", "image/jpeg")
        if not content_type.startswith("image/") or not response.content:
            return None
        return response.content, content_type


def build_discord_payload(
    listing: PropertyListing,
    attachment_filenames: list[str] | None = None,
    photo_start: int = 1,
    photo_total: int | None = None,
    include_details: bool = True,
) -> dict:
    attachment_filenames = attachment_filenames or []
    title_parts = [listing.complex_name]
    if listing.building_name:
        title_parts.append(listing.building_name)

    specs = [
        listing.area_summary,
        f"{listing.floor}층" if listing.floor else "",
        listing.direction,
    ]
    confirmed = _format_confirmed_date(listing.confirmed_date)
    description = listing.description.strip() or "상세 설명 없음"

    detail_embed = {
        "title": " ".join(title_parts),
        "url": listing.source_url,
        "description": description[:4096],
        "color": 0x03C75A,
        "fields": [
            {
                "name": "거래 / 가격",
                "value": f"**{listing.trade_type_name} {listing.price}**",
                "inline": False,
            },
            {
                "name": "주요 스펙",
                "value": " · ".join(value for value in specs if value) or "-",
                "inline": False,
            },
            {
                "name": "확인일",
                "value": confirmed or "-",
                "inline": True,
            },
            {
                "name": "중개사",
                "value": listing.realtor_name or "-",
                "inline": True,
            },
            {
                "name": "중개사 휴대전화",
                "value": listing.realtor_phone or "-",
                "inline": True,
            },
            {
                "name": "회사까지 대중교통",
                "value": (
                    f"약 {listing.commute_minutes}분"
                    if listing.commute_minutes is not None
                    else "-"
                ),
                "inline": True,
            },
        ],
        "footer": {
            "text": f"매물번호 {listing.article_id} · 네이버페이 부동산"
        },
    }
    if attachment_filenames:
        detail_embed["image"] = {
            "url": f"attachment://{attachment_filenames[0]}"
        }

    embeds: list[dict] = []
    if include_details:
        embeds.append(detail_embed)
        remaining_filenames = attachment_filenames[1:]
    else:
        remaining_filenames = attachment_filenames

    for filename in remaining_filenames:
        embeds.append(
            {
                "url": listing.source_url,
                "image": {"url": f"attachment://{filename}"},
            }
        )

    if not include_details and embeds:
        end = photo_start + len(attachment_filenames) - 1
        embeds[0]["title"] = f"추가 사진 {photo_start}-{end} / {photo_total or end}"

    payload = {
        "username": "네이버 부동산 매물 알리미",
        "allowed_mentions": {"parse": []},
        "embeds": embeds or [detail_embed],
    }
    if include_details:
        payload["components"] = [
            {
                "type": 1,
                "components": [
                    {
                        "type": 2,
                        "style": 5,
                        "label": "네이버 부동산에서 보기",
                        "url": listing.source_url,
                    }
                ],
            }
        ]
    return payload


def _image_filename(content_type: str, index: int) -> str:
    extension = {
        "image/png": "png",
        "image/webp": "webp",
        "image/gif": "gif",
    }.get(content_type.split(";")[0].lower(), "jpg")
    return f"property-{index:03d}.{extension}"


def _with_webhook_query(url: str) -> str:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update({"wait": "true", "with_components": "true"})
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
    )


def _format_confirmed_date(value: str) -> str:
    if len(value) != 8 or not value.isdigit():
        return value
    try:
        return datetime.strptime(value, "%Y%m%d").strftime("%Y-%m-%d")
    except ValueError:
        return value
