from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from app.config import Settings
from app.commute import TransitCommuteFilter
from app.crawler import NaverLandCrawler
from app.database import PropertyRepository
from app.models import PropertyListing, RunState
from app.notifier import DiscordNotifier

logger = logging.getLogger(__name__)


class TrackerService:
    def __init__(
        self,
        settings: Settings,
        crawler: NaverLandCrawler,
        repository: PropertyRepository,
        notifier: DiscordNotifier,
        commute_filter: TransitCommuteFilter,
    ):
        self.settings = settings
        self.crawler = crawler
        self.repository = repository
        self.notifier = notifier
        self.commute_filter = commute_filter
        self.timezone = ZoneInfo(settings.timezone)
        self.state = RunState()
        self._run_lock = asyncio.Lock()

    async def run_once(self) -> dict:
        if self._run_lock.locked():
            return {"accepted": False, "reason": "crawl already running"}

        async with self._run_lock:
            self.state.running = True
            self.state.last_started_at = datetime.now(self.timezone)
            self.state.last_error = None
            self.state.last_seen_count = 0
            self.state.last_commute_eligible_count = 0
            self.state.last_new_count = 0
            self.state.last_notified_count = 0
            self.state.last_baseline_count = 0

            try:
                self.commute_filter.ensure_configured()
                listings = await asyncio.to_thread(self.crawler.crawl)
                listings = _deduplicate(listings)
                self.state.last_seen_count = len(listings)
                evaluated = await self.commute_filter.evaluate(listings)
                listings = [
                    listing
                    for listing in evaluated
                    if listing.commute_minutes is not None
                    and listing.commute_minutes
                    <= self.settings.commute_max_minutes
                ]
                self.state.last_commute_eligible_count = len(listings)

                first_run = (
                    self.repository.get_metadata("search_fingerprint")
                    != self.settings.search_fingerprint
                )
                new_evaluated_ids = {
                    listing.article_id
                    for listing in self.repository.filter_new(evaluated)
                }
                refreshed = self.repository.update_existing(
                    listing
                    for listing in evaluated
                    if listing.article_id not in new_evaluated_ids
                )
                new_listings = self.repository.filter_new(listings)
                self.state.last_new_count = len(new_listings)

                if (
                    first_run
                    and not self.settings.notify_on_first_run
                ):
                    saved = self.repository.save_many(new_listings, notified=False)
                    self.repository.mark_initialized()
                    self.repository.set_metadata(
                        "search_fingerprint",
                        self.settings.search_fingerprint,
                    )
                    self.state.last_baseline_count = saved
                    logger.info("Saved %d listings as initial baseline", saved)
                else:
                    failures: list[str] = []
                    for listing in new_listings:
                        try:
                            await self.notifier.send_listing(listing)
                            self.repository.save(listing, notified=True)
                            self.state.last_notified_count += 1
                        except Exception as exc:
                            logger.exception(
                                "Failed to notify listing %s",
                                listing.article_id,
                            )
                            failures.append(f"{listing.article_id}: {exc}")

                    if failures:
                        raise RuntimeError(
                            f"{len(failures)} Discord notifications failed; "
                            f"first error: {failures[0]}"
                        )
                    if first_run:
                        self.repository.mark_initialized()
                        self.repository.set_metadata(
                            "search_fingerprint",
                            self.settings.search_fingerprint,
                        )

                self.state.last_success_at = datetime.now(self.timezone)
                return {
                    "accepted": True,
                    "seen": self.state.last_seen_count,
                    "commute_eligible": self.state.last_commute_eligible_count,
                    "new": self.state.last_new_count,
                    "refreshed": refreshed,
                    "notified": self.state.last_notified_count,
                    "baseline": self.state.last_baseline_count,
                }
            except Exception as exc:
                self.state.last_error = str(exc)
                logger.exception("Tracker pipeline failed")
                return {"accepted": True, "error": str(exc)}
            finally:
                self.state.running = False
                self.state.last_completed_at = datetime.now(self.timezone)


def _deduplicate(listings: list[PropertyListing]) -> list[PropertyListing]:
    return list({listing.article_id: listing for listing in listings}.values())
