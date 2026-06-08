from __future__ import annotations

import asyncio

from rich.console import Console
from rich.table import Table

from app.commute import TransitCommuteFilter
from app.config import get_settings
from app.crawler import NaverLandCrawler
from app.database import PropertyRepository


async def run() -> None:
    settings = get_settings()
    repository = PropertyRepository(settings.database_path, settings.timezone)
    repository.initialize()
    commute_filter = TransitCommuteFilter(settings, repository)
    try:
        candidates = await asyncio.to_thread(
            NaverLandCrawler(settings).crawl,
            100,
        )
        listings = (await commute_filter.filter(candidates))[:5]
    finally:
        await commute_filter.close()

    table = Table(
        title=(
            f"{settings.region_name} 전세/월세 최근 매물 5개 "
            f"(보증금 ≤ {settings.max_deposit_manwon:,}만원, "
            f"월세 ≤ {settings.max_monthly_rent_manwon:,}만원)"
        ),
        show_lines=True,
        header_style="bold green",
    )
    table.add_column("매물 ID", style="cyan", no_wrap=True)
    table.add_column("단지 / 동")
    table.add_column("거래")
    table.add_column("가격", style="bold")
    table.add_column("면적")
    table.add_column("층 / 방향")
    table.add_column("사진")
    table.add_column("회사 통근")
    table.add_column("중개사 연락처")
    table.add_column("매물 설명")
    table.add_column("확인일")

    for listing in listings:
        table.add_row(
            listing.article_id,
            " ".join(
                value
                for value in (listing.complex_name, listing.building_name)
                if value
            ),
            listing.trade_type_name,
            listing.price,
            listing.area_summary,
            " / ".join(value for value in (listing.floor, listing.direction) if value),
            f"{len(listing.image_urls)}장",
            (
                f"{listing.commute_minutes}분"
                if listing.commute_minutes is not None
                else "-"
            ),
            listing.realtor_phone or "-",
            listing.description,
            listing.confirmed_date,
        )

    Console().print(table)
    if not listings:
        Console().print("[yellow]현재 조건에 해당하는 매물이 없습니다.[/yellow]")


if __name__ == "__main__":
    asyncio.run(run())
