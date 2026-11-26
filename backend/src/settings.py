"""Application settings, read from environment variables and backend/.env."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    # "fabric": query the Fabric Warehouse and trigger Fabric jobs.
    # "local": query a DuckDB file built by the local medallion ETL (same gold schema).
    data_backend: Literal["fabric", "local"] = "local"

    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    query_cache_seconds: int = 300
    # Public demo: dashboards only, refresh jobs cannot be started.
    read_only: bool = False
    # Run the dashboards' default queries and forecasts once at startup, so first visitors hit the cache.
    warm_cache: bool = False

    # ---- Ingestion scope (shared by Fabric notebooks and the local ETL) ----
    taxi_start_month: str = "2024-10"
    taxi_end_month: str = "2026-09"
    # TLC services to ingest: yellow cabs, green cabs, high-volume for-hire (Uber/Lyft, ~500 MB/month)
    trip_services: list[str] = ["yellow", "green", "fhvhv"]
    openaq_api_key: str | None = None
    openaq_center_lat: float = 40.7128
    openaq_center_lon: float = -74.0060
    openaq_radius_m: int = 25_000
    gdp_countries: list[str] = ["USA", "EMU"]

    # ---- Assistant (OpenAI Responses API + local BM25 over the project docs) ----
    openai_api_key: str | None = None
    assistant_model: str = "gpt-6-luna"
    # none | low | medium | high | xhigh | max
    assistant_effort: str = "low"
    assistant_max_rounds: int = 8
    # Questions per hour, per client and for the whole server (0 = no limit). Each question costs tokens.
    assistant_requests_per_hour: int = 0
    assistant_global_requests_per_hour: int = 0

    # ---- Local mode ----
    local_data_dir: Path = BACKEND_DIR / "data"

    # ---- Fabric mode ----
    fabric_sql_server: str | None = Field(
        default=None, description="<id>.datawarehouse.fabric.microsoft.com"
    )
    fabric_warehouse: str = "wh_analytics"
    # ActiveDirectoryServicePrincipal | ActiveDirectoryDefault | ActiveDirectoryInteractive
    fabric_sql_auth: str = "ActiveDirectoryDefault"
    azure_tenant_id: str | None = None
    azure_client_id: str | None = None
    azure_client_secret: str | None = None
    fabric_workspace_id: str | None = None
    # JSON object: {"daily_refresh": {"item_id": "...", "job_type": "Pipeline", "label": "..."}}
    fabric_jobs: dict[str, dict[str, str]] = {}

    @property
    def duckdb_path(self) -> Path:
        # Not "gold.duckdb": DuckDB names the catalog after the file, which would clash with schema gold.
        return self.local_data_dir / "warehouse.duckdb"

    def taxi_months(self) -> list[str]:
        return month_range(self.taxi_start_month, self.taxi_end_month)

    def window(self) -> tuple[date, date]:
        """First and last calendar day covered by the configured taxi months."""
        y0, m0 = map(int, self.taxi_start_month.split("-"))
        y1, m1 = map(int, self.taxi_end_month.split("-"))
        nxt = date(y1 + (m1 == 12), m1 % 12 + 1, 1)
        return date(y0, m0, 1), date.fromordinal(nxt.toordinal() - 1)


def month_range(start: str, end: str) -> list[str]:
    y, m = map(int, start.split("-"))
    ye, me = map(int, end.split("-"))
    out: list[str] = []
    while (y, m) <= (ye, me):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


@lru_cache
def get_settings() -> Settings:
    return Settings()
