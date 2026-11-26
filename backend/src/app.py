"""FastAPI service for the NYC mobility / air quality / economy analytics platform.

Run (from backend/):
    .venv/Scripts/python -m uvicorn app:app --app-dir src --reload
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import date
from typing import Annotated, Any, Literal

import openai
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from analytics import Analytics
from assistant import AnalyticsTools, Assistant, AssistantNotConfiguredError
from db import GoldNotBuiltError, LocalDatabase, get_database
from forecast import InsufficientHistoryError, TripForecaster
from jobs import (
    FabricJobRunner,
    JobAlreadyRunningError,
    JobRunner,
    LocalJobRunner,
    UnknownJobError,
)
from rag import DocIndex
from ratelimit import RateLimiter
from settings import get_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

settings = get_settings()
database = get_database(settings)
analytics = Analytics(database, settings.query_cache_seconds)
forecaster = TripForecaster(analytics)


def _on_gold_built(path: Any) -> None:
    if isinstance(database, LocalDatabase):
        database.swap_in(path)
    analytics.clear_cache()
    forecaster.clear()


runner: JobRunner = (
    FabricJobRunner(settings) if settings.data_backend == "fabric" else LocalJobRunner(settings, _on_gold_built)
)

assistant = Assistant(
    AnalyticsTools(analytics, DocIndex.from_repo(), forecaster),
    (lambda: openai.OpenAI(api_key=settings.openai_api_key, timeout=90.0, max_retries=2))
    if settings.openai_api_key
    else None,
    model=settings.assistant_model,
    effort=settings.assistant_effort,
    max_rounds=settings.assistant_max_rounds,
)
assistant_limit = RateLimiter(settings.assistant_requests_per_hour, settings.assistant_global_requests_per_hour)


def _client_id(request: Request) -> str:
    # Behind Vercel and the Azure ingress the caller is the first X-Forwarded-For entry.
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() or (request.client.host if request.client else "unknown")

app = FastAPI(
    title="NYC Mobility, Air Quality & Economy API",
    version="1.0.0",
    description="Serves the gold star schema (Fabric Warehouse or local DuckDB) and orchestrates refresh jobs.",
)
app.add_middleware(
    CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST"], allow_headers=["*"]
)
# Daily series are 75-160 KB of JSON per page; gzip cuts that to about a sixth.
app.add_middleware(GZipMiddleware, minimum_size=1024)

if settings.warm_cache:
    from warmup import warm_in_background

    warm_in_background(analytics, forecaster)


@app.exception_handler(GoldNotBuiltError)
async def _gold_missing(_: Request, exc: GoldNotBuiltError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc), "code": "gold_not_built"})


Parameter = Literal["pm25", "no2", "o3"]
# all | yellow cabs | green cabs | rideshare (Uber, Lyft and other high-volume for-hire)
Service = Literal["all", "yellow", "green", "rideshare"]


class Range:
    """Shared ?start=YYYY-MM-DD&end=YYYY-MM-DD filter; defaults to the full taxi coverage."""

    def __init__(self, start: date | None = None, end: date | None = None):
        if start is None or end is None:
            d0, d1 = analytics.default_range()
            start, end = start or d0, end or d1
        if start > end:
            raise HTTPException(422, "start must be on or before end")
        self.start, self.end = start, end

    def echo(self) -> dict[str, str]:
        return {"start": self.start.isoformat(), "end": self.end.isoformat()}


R = Annotated[Range, Depends()]

# --------------------------------------------------------------------------- meta


@app.get("/api/health")
def health() -> dict[str, Any]:
    try:
        database.ping()
        db_ok, detail = True, None
    except Exception as exc:  # noqa: BLE001
        db_ok, detail = False, str(exc)
    return {"status": "ok" if db_ok else "degraded", "backend": settings.data_backend, "database": db_ok, "detail": detail}


@app.get("/api/meta/coverage")
def coverage() -> dict[str, Any]:
    return {"backend": settings.data_backend, "read_only": settings.read_only, **analytics.coverage()}


# --------------------------------------------------------------------------- mobility


@app.get("/api/mobility/summary")
def mobility_summary(r: R, service: Service = "all") -> dict[str, Any]:
    return {"range": r.echo(), "service": service, **analytics.mobility_summary(r.start, r.end, service)}


@app.get("/api/mobility/daily")
def mobility_daily(r: R, service: Service = "all") -> dict[str, Any]:
    return {"range": r.echo(), "rows": analytics.mobility_daily(r.start, r.end, service)}


@app.get("/api/mobility/hourly")
def mobility_hourly(r: R, service: Service = "all") -> dict[str, Any]:
    return {"range": r.echo(), "rows": analytics.mobility_hourly(r.start, r.end, service)}


@app.get("/api/mobility/zones")
def mobility_zones(r: R, limit: Annotated[int, Query(ge=1, le=265)] = 15, service: Service = "all") -> dict[str, Any]:
    return {"range": r.echo(), "rows": analytics.mobility_zones(r.start, r.end, limit, service)}


@app.get("/api/mobility/boroughs")
def mobility_boroughs(r: R, service: Service = "all") -> dict[str, Any]:
    return {"range": r.echo(), "rows": analytics.mobility_boroughs(r.start, r.end, service)}


@app.get("/api/mobility/monthly")
def mobility_monthly(r: R, service: Service = "all") -> dict[str, Any]:
    return {"range": r.echo(), "rows": analytics.mobility_monthly(r.start, r.end, service)}


@app.get("/api/mobility/services")
def mobility_services(r: R) -> dict[str, Any]:
    return {"range": r.echo(), **analytics.mobility_services(r.start, r.end)}


# --------------------------------------------------------------------------- air quality


@app.get("/api/air/daily")
def air_daily(r: R, parameter: Parameter = "pm25") -> dict[str, Any]:
    return {"range": r.echo(), **analytics.air_daily(r.start, r.end, parameter)}


@app.get("/api/air/hourly")
def air_hourly(r: R, parameter: Parameter = "pm25") -> dict[str, Any]:
    return {"range": r.echo(), "parameter": parameter, "rows": analytics.air_hourly(r.start, r.end, parameter)}


@app.get("/api/air/locations")
def air_locations(r: R, parameter: Parameter = "pm25") -> dict[str, Any]:
    return {"range": r.echo(), "parameter": parameter, "rows": analytics.air_locations(r.start, r.end, parameter)}


@app.get("/api/air/monthly")
def air_monthly(r: R) -> dict[str, Any]:
    return {"range": r.echo(), "rows": analytics.air_monthly(r.start, r.end)}


# --------------------------------------------------------------------------- correlation


@app.get("/api/correlation")
def correlation(r: R, parameter: Parameter = "pm25", service: Service = "all") -> dict[str, Any]:
    return {"range": r.echo(), **analytics.correlation(r.start, r.end, parameter, service)}


# --------------------------------------------------------------------------- economy


@app.get("/api/economy/fx")
def economy_fx(r: R, service: Service = "all") -> dict[str, Any]:
    return {"range": r.echo(), "service": service, **analytics.economy_fx(r.start, r.end, service)}


@app.get("/api/economy/yearly")
def economy_yearly(service: Service = "all") -> dict[str, Any]:
    return analytics.economy_yearly(service)


# --------------------------------------------------------------------------- forecast


@app.get("/api/forecast")
def trip_forecast(target: Literal["trips", "revenue"] = "trips", service: Service = "all") -> Any:
    try:
        return forecaster.run(target, service)
    except InsufficientHistoryError as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc), "code": "insufficient_history"})


# --------------------------------------------------------------------------- assistant


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)


@app.get("/api/assistant/status")
def assistant_status() -> dict[str, Any]:
    return {
        "configured": assistant.configured,
        "model": assistant.model,
        "requests_per_hour": settings.assistant_requests_per_hour or None,
    }


@app.post("/api/assistant/chat")
def assistant_chat(body: ChatRequest, request: Request) -> Any:
    if body.messages[-1].role != "user":
        raise HTTPException(422, "The last message must come from the user")
    if assistant.configured:
        wait = assistant_limit.check(_client_id(request))
        if wait is not None:
            minutes = max(1, round(wait / 60))
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": str(int(wait) + 1)},
                content={
                    "detail": f"This demo allows a limited number of questions per hour. Try again in about {minutes} min.",
                    "code": "assistant_rate_limited",
                },
            )
    try:
        ans = assistant.ask([m.model_dump() for m in body.messages])
    except AssistantNotConfiguredError as exc:
        return JSONResponse(status_code=503, content={"detail": str(exc), "code": "assistant_not_configured"})
    except openai.AuthenticationError:
        return JSONResponse(status_code=502, content={"detail": "OpenAI rejected the API key.", "code": "llm_auth"})
    except openai.RateLimitError:
        return JSONResponse(
            status_code=429,
            content={"detail": "OpenAI rate limit or quota reached. Try again later.", "code": "llm_rate_limit"},
        )
    except openai.APIConnectionError:
        return JSONResponse(status_code=502, content={"detail": "Could not reach OpenAI.", "code": "llm_unreachable"})
    except openai.APIStatusError as exc:
        return JSONResponse(
            status_code=502, content={"detail": f"OpenAI returned an error ({exc.status_code}).", "code": "llm_error"}
        )
    return asdict(ans)


# --------------------------------------------------------------------------- jobs


@app.get("/api/jobs")
def list_jobs() -> dict[str, Any]:
    out = []
    for d in runner.definitions():
        try:
            latest = runner.instances(d.key, limit=1)
        except Exception as exc:  # noqa: BLE001 - one failing item must not hide the others
            latest, d_err = [], str(exc)
        else:
            d_err = None
        out.append({**asdict(d), "latest": asdict(latest[0]) if latest else None, "error": d_err})
    return {"backend": settings.data_backend, "read_only": settings.read_only, "jobs": out}


@app.post("/api/jobs/{key}/run", status_code=202)
def run_job(key: str) -> Any:
    if settings.read_only:
        return JSONResponse(
            status_code=403,
            content={"detail": "Refresh jobs are turned off on this public demo.", "code": "read_only"},
        )
    try:
        return asdict(runner.run(key))
    except UnknownJobError:
        raise HTTPException(404, f"Unknown job '{key}'") from None
    except JobAlreadyRunningError as exc:
        raise HTTPException(409, str(exc)) from None


@app.get("/api/jobs/{key}/instances")
def job_instances(key: str, limit: Annotated[int, Query(ge=1, le=100)] = 20) -> dict[str, Any]:
    try:
        return {"rows": [asdict(x) for x in runner.instances(key, limit)]}
    except UnknownJobError:
        raise HTTPException(404, f"Unknown job '{key}'") from None


@app.get("/api/jobs/{key}/instances/{instance_id}")
def job_instance(key: str, instance_id: str) -> dict[str, Any]:
    try:
        return asdict(runner.instance(key, instance_id))
    except UnknownJobError:
        raise HTTPException(404, "Unknown job instance") from None
