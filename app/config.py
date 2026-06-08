from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    discord_webhook_url: str = ""
    region_code: str = "1117010400"
    region_codes: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["1117010400", "1117010100"]
    )
    region_name: str = "서울시 용산구 갈월동·후암동"
    region_center_lat: float = 37.5502
    region_center_lon: float = 126.9782
    real_estate_types: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "APT",
            "OPST",
            "VL",
            "DDDGG",
            "JWJT",
            "SGJT",
            "HOJT",
            "OR",
        ]
    )
    complex_ids: Annotated[list[str], NoDecode] = Field(
        default_factory=list
    )
    trade_types: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["B1", "B2"]
    )
    max_deposit_manwon: int = Field(default=25000, ge=0)
    max_monthly_rent_manwon: int = Field(default=100, ge=0)
    min_jeonse_deposit_manwon: int = Field(default=5000, ge=0)
    min_monthly_deposit_manwon: int = Field(default=500, ge=0)
    min_monthly_rent_manwon: int = Field(default=30, ge=0)
    min_exclusive_pyeong: float = Field(default=7, ge=0)
    exclude_basement_and_first_floor: bool = True
    google_maps_api_key: str = ""
    commute_destination_address: str = "서울특별시 용산구 한강대로 372"
    commute_max_minutes: int = Field(default=30, ge=1, le=180)
    commute_arrival_hour: int = Field(default=9, ge=0, le=23)
    commute_cache_days: int = Field(default=7, ge=1, le=30)
    commute_prefilter_radius_km: float = Field(default=12, ge=1, le=50)
    schedule_minutes: int = Field(default=12, ge=10, le=15)
    notify_on_first_run: bool = False
    max_pages: int = Field(default=3, ge=1, le=20)
    max_listings_per_complex: int = Field(default=100, ge=1, le=1000)
    database_path: Path = Path("./data/naverland.db")
    timezone: str = "Asia/Seoul"
    crawler_sleep_min_seconds: float = Field(default=1.5, ge=0.5, le=30)
    crawler_sleep_max_seconds: float = Field(default=3.5, ge=0.5, le=60)
    log_level: str = "INFO"

    @field_validator(
        "complex_ids",
        "region_codes",
        "trade_types",
        "real_estate_types",
        mode="before",
    )
    @classmethod
    def split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("complex_ids")
    @classmethod
    def validate_complex_ids(cls, value: list[str]) -> list[str]:
        if any(not item.isdigit() for item in value):
            raise ValueError("COMPLEX_IDS must contain numeric complex IDs")
        return list(dict.fromkeys(value))

    @field_validator("region_code")
    @classmethod
    def validate_region_code(cls, value: str) -> str:
        if value and (not value.isdigit() or len(value) != 10):
            raise ValueError("REGION_CODE must be a 10-digit Naver cortar number")
        return value

    @field_validator("region_codes")
    @classmethod
    def validate_region_codes(cls, value: list[str]) -> list[str]:
        if any(not item.isdigit() or len(item) != 10 for item in value):
            raise ValueError("REGION_CODES must contain 10-digit Naver cortar numbers")
        return list(dict.fromkeys(value))

    @field_validator("real_estate_types")
    @classmethod
    def validate_real_estate_types(cls, value: list[str]) -> list[str]:
        normalized = [item.upper() for item in value]
        if not normalized:
            raise ValueError("REAL_ESTATE_TYPES must not be empty")
        return list(dict.fromkeys(normalized))

    @field_validator("trade_types")
    @classmethod
    def validate_trade_types(cls, value: list[str]) -> list[str]:
        allowed = {"A1", "B1", "B2", "B3"}
        normalized = [item.upper() for item in value]
        invalid = set(normalized) - allowed
        if not normalized or invalid:
            raise ValueError(f"TRADE_TYPES contains unsupported values: {sorted(invalid)}")
        return list(dict.fromkeys(normalized))

    @model_validator(mode="after")
    def validate_settings(self) -> "Settings":
        if self.crawler_sleep_min_seconds > self.crawler_sleep_max_seconds:
            raise ValueError(
                "CRAWLER_SLEEP_MIN_SECONDS must be <= CRAWLER_SLEEP_MAX_SECONDS"
            )
        if not self.region_codes and not self.region_code and not self.complex_ids:
            raise ValueError(
                "Set REGION_CODES, REGION_CODE, or at least one COMPLEX_IDS value"
            )
        return self

    @property
    def search_region_codes(self) -> list[str]:
        return self.region_codes or ([self.region_code] if self.region_code else [])

    @property
    def search_fingerprint(self) -> str:
        search_config = {
            "region_codes": self.search_region_codes,
            "complex_ids": self.complex_ids,
            "real_estate_types": self.real_estate_types,
            "trade_types": self.trade_types,
            "max_deposit_manwon": self.max_deposit_manwon,
            "max_monthly_rent_manwon": self.max_monthly_rent_manwon,
            "min_jeonse_deposit_manwon": self.min_jeonse_deposit_manwon,
            "min_monthly_deposit_manwon": self.min_monthly_deposit_manwon,
            "min_monthly_rent_manwon": self.min_monthly_rent_manwon,
            "min_exclusive_pyeong": self.min_exclusive_pyeong,
            "exclude_basement_and_first_floor": (
                self.exclude_basement_and_first_floor
            ),
            "commute_destination_address": self.commute_destination_address,
            "commute_max_minutes": self.commute_max_minutes,
            "commute_arrival_hour": self.commute_arrival_hour,
        }
        serialized = json.dumps(search_config, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(serialized.encode()).hexdigest()


@lru_cache
def get_settings() -> Settings:
    return Settings()
