from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.schedulers.base import STATE_PAUSED
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.commute import TransitCommuteFilter
from app.crawler import NaverLandCrawler
from app.database import PropertyRepository
from app.media import validate_image_url
from app.notifier import DiscordNotifier
from app.service import TrackerService

settings = get_settings()
frontend_dir = Path(__file__).parent / "frontend"

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    repository = PropertyRepository(settings.database_path, settings.timezone)
    repository.initialize()
    notifier = DiscordNotifier(settings.discord_webhook_url)
    media_client = httpx.AsyncClient(
        timeout=20,
        headers={
            "Referer": "https://new.land.naver.com/",
            "User-Agent": "Mozilla/5.0",
        },
    )
    service = TrackerService(
        settings=settings,
        crawler=NaverLandCrawler(settings),
        repository=repository,
        notifier=notifier,
        commute_filter=TransitCommuteFilter(settings, repository),
    )
    scheduler = AsyncIOScheduler(timezone=settings.timezone)
    scheduler.add_job(
        service.run_once,
        trigger=IntervalTrigger(
            minutes=settings.schedule_minutes,
            timezone=settings.timezone,
        ),
        id="naverland-crawl",
        name="Naver Land crawl and Discord notification",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=180,
        next_run_time=(
            datetime.now(ZoneInfo(settings.timezone))
            if settings.google_maps_api_key
            else None
        ),
    )
    scheduler.start()

    app.state.repository = repository
    app.state.notifier = notifier
    app.state.media_client = media_client
    app.state.service = service
    app.state.scheduler = scheduler

    try:
        yield
    finally:
        scheduler.shutdown(wait=False)
        await service.commute_filter.close()
        await notifier.close()
        await media_client.aclose()


app = FastAPI(
    title="Naver Land Tracker",
    version="0.1.0",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=frontend_dir), name="static")


@app.get("/", include_in_schema=False)
async def dashboard() -> FileResponse:
    return FileResponse(frontend_dir / "index.html")


@app.get("/health")
async def health(request: Request) -> dict:
    scheduler: AsyncIOScheduler = request.app.state.scheduler
    service: TrackerService = request.app.state.service
    repository: PropertyRepository = request.app.state.repository
    job = scheduler.get_job("naverland-crawl")

    return {
        "status": (
            "degraded"
            if service.state.last_error or not settings.google_maps_api_key
            else "ok"
        ),
        "scheduler": {
            "running": scheduler.running,
            "paused": scheduler.state == STATE_PAUSED,
            "interval_minutes": settings.schedule_minutes,
            "next_run_time": job.next_run_time if job else None,
            "job_scheduled": bool(job and job.next_run_time),
        },
        "crawl": service.state.model_dump(mode="json"),
        "stored_properties": repository.count(),
        "favorite_properties": repository.favorite_count(),
        "regions": {
            "codes": settings.search_region_codes,
            "name": settings.region_name,
        },
        "real_estate_types": settings.real_estate_types,
        "trade_types": settings.trade_types,
        "max_deposit_manwon": settings.max_deposit_manwon,
        "max_monthly_rent_manwon": settings.max_monthly_rent_manwon,
        "minimums": {
            "exclusive_pyeong": settings.min_exclusive_pyeong,
            "jeonse_deposit_manwon": settings.min_jeonse_deposit_manwon,
            "monthly_deposit_manwon": settings.min_monthly_deposit_manwon,
            "monthly_rent_manwon": settings.min_monthly_rent_manwon,
        },
        "excluded_floors": (
            ["basement", "first"]
            if settings.exclude_basement_and_first_floor
            else []
        ),
        "commute": {
            "destination": settings.commute_destination_address,
            "max_minutes": settings.commute_max_minutes,
            "arrival_hour": settings.commute_arrival_hour,
            "configured": bool(settings.google_maps_api_key),
        },
    }


@app.get("/properties")
async def list_properties(
    request: Request,
    limit: int | None = Query(default=None, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    include_raw: bool = Query(default=False),
) -> dict:
    repository: PropertyRepository = request.app.state.repository
    properties = repository.list_all(
        limit=limit,
        offset=offset,
        include_raw=include_raw,
    )
    return {
        "total": repository.count(),
        "favorite_total": repository.favorite_count(),
        "limit": limit,
        "offset": offset,
        "items": [
            property_.model_dump(mode="json")
            for property_ in properties
        ],
    }


@app.put("/properties/{article_id}/favorite")
async def update_property_favorite(
    article_id: str,
    request: Request,
    favorite: bool = Query(...),
) -> dict:
    repository: PropertyRepository = request.app.state.repository
    if not repository.set_favorite(article_id, favorite):
        raise HTTPException(status_code=404, detail="Property not found")
    return {"article_id": article_id, "is_favorite": favorite}


@app.delete("/properties/{article_id}")
async def delete_property(article_id: str, request: Request) -> dict:
    repository: PropertyRepository = request.app.state.repository
    if not repository.soft_delete(article_id):
        raise HTTPException(status_code=404, detail="Property not found")
    return {"article_id": article_id, "deleted": True}


@app.get("/media", include_in_schema=False)
async def proxy_image(request: Request, url: str) -> Response:
    try:
        validated_url = validate_image_url(url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    client: httpx.AsyncClient = request.app.state.media_client
    try:
        upstream = await client.get(validated_url)
        upstream.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Image fetch failed") from exc

    content_type = upstream.headers.get("content-type", "image/jpeg")
    if not content_type.startswith("image/"):
        raise HTTPException(status_code=502, detail="Upstream was not an image")
    return Response(
        content=upstream.content,
        media_type=content_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.post("/scheduler/run")
async def run_now(request: Request) -> dict:
    service: TrackerService = request.app.state.service
    asyncio.create_task(service.run_once())
    return {"accepted": True}


@app.post("/scheduler/pause")
async def pause_scheduler(request: Request) -> dict:
    scheduler: AsyncIOScheduler = request.app.state.scheduler
    scheduler.pause()
    return {"paused": True}


@app.post("/scheduler/resume")
async def resume_scheduler(request: Request) -> dict:
    scheduler: AsyncIOScheduler = request.app.state.scheduler
    scheduler.resume()
    return {"paused": False}
