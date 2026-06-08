from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable, Iterator
from zoneinfo import ZoneInfo

from app.models import PropertyListing, StoredProperty


class PropertyRepository:
    def __init__(self, database_path: Path, timezone: str = "Asia/Seoul"):
        self.database_path = database_path
        self.timezone = ZoneInfo(timezone)

    def initialize(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS properties (
                    article_id TEXT PRIMARY KEY,
                    complex_id TEXT NOT NULL,
                    complex_name TEXT NOT NULL,
                    building_name TEXT NOT NULL DEFAULT '',
                    trade_type_code TEXT NOT NULL,
                    trade_type_name TEXT NOT NULL,
                    price TEXT NOT NULL,
                    area_name TEXT NOT NULL DEFAULT '',
                    supply_area_m2 REAL,
                    exclusive_area_m2 REAL,
                    floor TEXT NOT NULL DEFAULT '',
                    direction TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    confirmed_date TEXT NOT NULL DEFAULT '',
                    realtor_name TEXT NOT NULL DEFAULT '',
                    realtor_phone TEXT NOT NULL DEFAULT '',
                    latitude REAL,
                    longitude REAL,
                    commute_minutes INTEGER,
                    commute_distance_meters INTEGER,
                    commute_checked_at TEXT,
                    source_url TEXT NOT NULL,
                    image_urls_json TEXT NOT NULL DEFAULT '[]',
                    raw_json TEXT NOT NULL,
                    first_seen_at TEXT NOT NULL,
                    notified_at TEXT,
                    is_favorite INTEGER NOT NULL DEFAULT 0,
                    is_deleted INTEGER NOT NULL DEFAULT 0,
                    deleted_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_properties_complex_id
                    ON properties (complex_id);
                CREATE INDEX IF NOT EXISTS idx_properties_first_seen_at
                    ON properties (first_seen_at);

                CREATE TABLE IF NOT EXISTS tracker_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS commute_cache (
                    cache_key TEXT PRIMARY KEY,
                    minutes INTEGER,
                    distance_meters INTEGER,
                    checked_at TEXT NOT NULL
                );
                """
            )
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(properties)")
            }
            if "image_urls_json" not in columns:
                connection.execute(
                    "ALTER TABLE properties "
                    "ADD COLUMN image_urls_json TEXT NOT NULL DEFAULT '[]'"
                )
            if "realtor_phone" not in columns:
                connection.execute(
                    "ALTER TABLE properties "
                    "ADD COLUMN realtor_phone TEXT NOT NULL DEFAULT ''"
                )
            if "commute_minutes" not in columns:
                connection.execute(
                    "ALTER TABLE properties ADD COLUMN commute_minutes INTEGER"
                )
            if "commute_distance_meters" not in columns:
                connection.execute(
                    "ALTER TABLE properties "
                    "ADD COLUMN commute_distance_meters INTEGER"
                )
            if "commute_checked_at" not in columns:
                connection.execute(
                    "ALTER TABLE properties ADD COLUMN commute_checked_at TEXT"
                )
            if "is_favorite" not in columns:
                connection.execute(
                    "ALTER TABLE properties "
                    "ADD COLUMN is_favorite INTEGER NOT NULL DEFAULT 0"
                )
            if "is_deleted" not in columns:
                connection.execute(
                    "ALTER TABLE properties "
                    "ADD COLUMN is_deleted INTEGER NOT NULL DEFAULT 0"
                )
            if "deleted_at" not in columns:
                connection.execute(
                    "ALTER TABLE properties ADD COLUMN deleted_at TEXT"
                )

    def is_initialized(self) -> bool:
        return self.get_metadata("initialized") == "true"

    def mark_initialized(self) -> None:
        self.set_metadata("initialized", "true")

    def get_metadata(self, key: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM tracker_metadata WHERE key = ?",
                (key,),
            ).fetchone()
        return None if row is None else str(row["value"])

    def set_metadata(self, key: str, value: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO tracker_metadata (key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def count(self) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM properties WHERE is_deleted = 0"
            ).fetchone()
        return int(row["count"])

    def favorite_count(self) -> int:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) AS count
                FROM properties
                WHERE is_deleted = 0 AND is_favorite = 1
                """
            ).fetchone()
        return int(row["count"])

    def clear_all(self) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM properties")
            connection.execute("DELETE FROM tracker_metadata")
            connection.execute("DELETE FROM commute_cache")

    def filter_new(
        self,
        listings: Iterable[PropertyListing],
    ) -> list[PropertyListing]:
        items = list(listings)
        if not items:
            return []

        ids = [item.article_id for item in items]
        existing: set[str] = set()
        with self._connect() as connection:
            for start in range(0, len(ids), 900):
                chunk = ids[start : start + 900]
                placeholders = ",".join("?" for _ in chunk)
                rows = connection.execute(
                    f"SELECT article_id FROM properties "
                    f"WHERE article_id IN ({placeholders})",
                    chunk,
                ).fetchall()
                existing.update(str(row["article_id"]) for row in rows)
        return [item for item in items if item.article_id not in existing]

    def list_all(
        self,
        limit: int | None = None,
        offset: int = 0,
        include_raw: bool = False,
    ) -> list[StoredProperty]:
        raw_column = "raw_json" if include_raw else "'{}' AS raw_json"
        pagination_sql = ""
        parameters: tuple[int, ...] = ()
        if limit is not None:
            pagination_sql = "LIMIT ? OFFSET ?"
            parameters = (limit, offset)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT
                    article_id, complex_id, complex_name, building_name,
                    trade_type_code, trade_type_name, price, area_name,
                    supply_area_m2, exclusive_area_m2, floor, direction,
                    description, confirmed_date, realtor_name, realtor_phone, latitude,
                    longitude, commute_minutes, commute_distance_meters,
                    commute_checked_at, source_url, image_urls_json, {raw_column},
                    first_seen_at, notified_at, is_favorite
                FROM properties
                WHERE is_deleted = 0
                ORDER BY first_seen_at DESC, article_id DESC
                {pagination_sql}
                """,
                parameters,
            ).fetchall()
        return [self._row_to_stored_property(row) for row in rows]

    def save(self, listing: PropertyListing, notified: bool) -> bool:
        now = datetime.now(self.timezone).isoformat()
        notified_at = now if notified else None
        values = (
            listing.article_id,
            listing.complex_id,
            listing.complex_name,
            listing.building_name,
            listing.trade_type_code,
            listing.trade_type_name,
            listing.price,
            listing.area_name,
            listing.supply_area_m2,
            listing.exclusive_area_m2,
            listing.floor,
            listing.direction,
            listing.description,
            listing.confirmed_date,
            listing.realtor_name,
            listing.realtor_phone,
            listing.latitude,
            listing.longitude,
            listing.commute_minutes,
            listing.commute_distance_meters,
            (
                listing.commute_checked_at.isoformat()
                if listing.commute_checked_at
                else None
            ),
            listing.source_url,
            json.dumps(listing.image_urls, ensure_ascii=False),
            json.dumps(listing.raw, ensure_ascii=False),
            now,
            notified_at,
        )
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO properties (
                    article_id, complex_id, complex_name, building_name,
                    trade_type_code, trade_type_name, price, area_name,
                    supply_area_m2, exclusive_area_m2, floor, direction,
                    description, confirmed_date, realtor_name, realtor_phone, latitude,
                    longitude, commute_minutes, commute_distance_meters,
                    commute_checked_at, source_url, image_urls_json, raw_json,
                    first_seen_at, notified_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                values,
            )
        return cursor.rowcount == 1

    def save_many(
        self,
        listings: Iterable[PropertyListing],
        notified: bool,
    ) -> int:
        return sum(self.save(listing, notified) for listing in listings)

    def update_existing(self, listings: Iterable[PropertyListing]) -> int:
        updated = 0
        with self._connect() as connection:
            for listing in listings:
                cursor = connection.execute(
                    """
                    UPDATE properties SET
                        complex_id = ?, complex_name = ?, building_name = ?,
                        trade_type_code = ?, trade_type_name = ?, price = ?,
                        area_name = ?, supply_area_m2 = ?, exclusive_area_m2 = ?,
                        floor = ?, direction = ?, description = ?,
                        confirmed_date = ?, realtor_name = ?, realtor_phone = ?,
                        latitude = ?, longitude = ?, commute_minutes = ?,
                        commute_distance_meters = ?, commute_checked_at = ?,
                        source_url = ?,
                        image_urls_json = ?, raw_json = ?
                    WHERE article_id = ?
                    """,
                    (
                        listing.complex_id,
                        listing.complex_name,
                        listing.building_name,
                        listing.trade_type_code,
                        listing.trade_type_name,
                        listing.price,
                        listing.area_name,
                        listing.supply_area_m2,
                        listing.exclusive_area_m2,
                        listing.floor,
                        listing.direction,
                        listing.description,
                        listing.confirmed_date,
                        listing.realtor_name,
                        listing.realtor_phone,
                        listing.latitude,
                        listing.longitude,
                        listing.commute_minutes,
                        listing.commute_distance_meters,
                        (
                            listing.commute_checked_at.isoformat()
                            if listing.commute_checked_at
                            else None
                        ),
                        listing.source_url,
                        json.dumps(listing.image_urls, ensure_ascii=False),
                        json.dumps(listing.raw, ensure_ascii=False),
                        listing.article_id,
                    ),
                )
                updated += cursor.rowcount
        return updated

    def set_favorite(self, article_id: str, is_favorite: bool) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE properties
                SET is_favorite = ?
                WHERE article_id = ? AND is_deleted = 0
                """,
                (int(is_favorite), article_id),
            )
        return cursor.rowcount == 1

    def soft_delete(self, article_id: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE properties
                SET is_deleted = 1, deleted_at = ?
                WHERE article_id = ? AND is_deleted = 0
                """,
                (datetime.now(self.timezone).isoformat(), article_id),
            )
        return cursor.rowcount == 1

    def get_commute_cache(
        self,
        cache_keys: Iterable[str],
        max_age_days: int,
    ) -> dict:
        from app.commute import CommuteEstimate

        keys = list(dict.fromkeys(cache_keys))
        if not keys:
            return {}
        cutoff = datetime.now(self.timezone) - timedelta(days=max_age_days)
        result: dict[str, CommuteEstimate] = {}
        with self._connect() as connection:
            for start in range(0, len(keys), 900):
                chunk = keys[start : start + 900]
                placeholders = ",".join("?" for _ in chunk)
                rows = connection.execute(
                    f"""
                    SELECT cache_key, minutes, distance_meters, checked_at
                    FROM commute_cache
                    WHERE cache_key IN ({placeholders})
                      AND checked_at >= ?
                    """,
                    (*chunk, cutoff.isoformat()),
                ).fetchall()
                for row in rows:
                    result[str(row["cache_key"])] = CommuteEstimate(
                        minutes=row["minutes"],
                        distance_meters=row["distance_meters"],
                        checked_at=datetime.fromisoformat(str(row["checked_at"])),
                    )
        return result

    def set_commute_cache(
        self,
        cache_key: str,
        minutes: int | None,
        distance_meters: int | None,
        checked_at: datetime,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO commute_cache (
                    cache_key, minutes, distance_meters, checked_at
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    minutes = excluded.minutes,
                    distance_meters = excluded.distance_meters,
                    checked_at = excluded.checked_at
                """,
                (
                    cache_key,
                    minutes,
                    distance_meters,
                    checked_at.isoformat(),
                ),
            )

    @staticmethod
    def _row_to_stored_property(row: sqlite3.Row) -> StoredProperty:
        return StoredProperty(
            article_id=str(row["article_id"]),
            complex_id=str(row["complex_id"]),
            complex_name=str(row["complex_name"]),
            building_name=str(row["building_name"]),
            trade_type_code=str(row["trade_type_code"]),
            trade_type_name=str(row["trade_type_name"]),
            price=str(row["price"]),
            area_name=str(row["area_name"]),
            supply_area_m2=row["supply_area_m2"],
            exclusive_area_m2=row["exclusive_area_m2"],
            floor=str(row["floor"]),
            direction=str(row["direction"]),
            description=str(row["description"]),
            confirmed_date=str(row["confirmed_date"]),
            realtor_name=str(row["realtor_name"]),
            realtor_phone=str(row["realtor_phone"]),
            latitude=row["latitude"],
            longitude=row["longitude"],
            commute_minutes=row["commute_minutes"],
            commute_distance_meters=row["commute_distance_meters"],
            commute_checked_at=row["commute_checked_at"],
            source_url=str(row["source_url"]),
            image_urls=_load_json_list(row["image_urls_json"]),
            raw=_load_json_object(row["raw_json"]),
            first_seen_at=str(row["first_seen_at"]),
            notified_at=row["notified_at"],
            is_favorite=bool(row["is_favorite"]),
        )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()


def _load_json_list(value: str) -> list[str]:
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return []
    return [str(item) for item in parsed] if isinstance(parsed, list) else []


def _load_json_object(value: str) -> dict:
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}
