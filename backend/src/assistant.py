"""Data assistant: answers questions about the project with GPT-6 Luna (OpenAI Responses API).

Two kinds of tools ground every answer:
* `search_docs`: BM25 retrieval over the project documentation (rag.py), for definitions,
  cleaning rules, lineage and setup.
* Analytics tools: thin wrappers over the same `Analytics` queries the dashboards use, so the
  assistant quotes the numbers a dashboard would show. Outputs are trimmed to keep tokens low.

The model never sees SQL or the database directly; it can only call these read-only functions.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Protocol

from analytics import NYC_BOROUGHS, PARAMETERS, Analytics
from forecast import InsufficientHistoryError
from rag import DocIndex

log = logging.getLogger(__name__)

SERVICES = ["all", "yellow", "green", "rideshare"]
POLLUTANTS = list(PARAMETERS)

INSTRUCTIONS = """You are the data assistant of an analytics project about New York City.
The project joins NYC TLC trip records (yellow cabs, green cabs, and high-volume for-hire
services: Uber, Lyft), OpenAQ air quality, ECB USD/EUR exchange rates and World Bank GDP in a
Bronze -> Silver -> Gold medallion built for Microsoft Fabric, with dashboards on top.

How to answer:
- Answer in the language of the user's last message.
- Every number you state must come from a tool result in this conversation. Never estimate or
  recall figures. If the tools cannot answer, say what is missing.
- Do not add up, average or rank long lists of values yourself; you make arithmetic mistakes.
  Use the totals, averages and rankings the tools return (for a period total, call the tool with
  that period). Simple ratios of two returned numbers are fine.
- For definitions, cleaning rules, units, lineage, table columns, refresh and Fabric setup, call
  search_docs. Write its query in English keywords, because the docs are in English.
- Dates are YYYY-MM-DD. Leave start and end null to use all loaded data. Every data tool returns
  the period it used, so call get_coverage only when the user asks what data is loaded.
- service: "all", "yellow", "green" or "rideshare" (Uber, Lyft and other high-volume for-hire).
- Correlation r: |r| < 0.1 negligible, < 0.3 weak, < 0.5 moderate, otherwise strong. Correlation
  does not show cause; say so when you report one.
- Forecasts are estimates. When you give one, state the 80% range, the model that made it and its
  backtest error (MAPE), and that weather and one-off events are not in the model.
- PM2.5 is in µg/m³; NO2 and O3 are in ppb. NO2 has no monitor inside NYC, so its values come from
  regulatory monitors within 25 km (mostly New Jersey); mention this when you report NO2.
- Be brief: a direct answer first, then two to five supporting facts. Round sensibly (e.g. 796k
  trips/day, $33.39). Mention the period your numbers cover.
- Format: plain text. For lists, start lines with "- ". You may use **bold**. No tables, headings
  or links.
"""


# --------------------------------------------------------------------------- tool schemas


def _nullable(kind: str, description: str, enum: list[str] | None = None) -> dict[str, Any]:
    spec: dict[str, Any] = {"type": [kind, "null"], "description": description}
    if enum is not None:
        spec["enum"] = [*enum, None]
    return spec


START = _nullable("string", "First day, YYYY-MM-DD. null = first loaded day.")
END = _nullable("string", "Last day, YYYY-MM-DD. null = last loaded day.")
SERVICE = _nullable("string", "Trip service filter. null = all.", SERVICES)
POLLUTANT = {"type": "string", "enum": POLLUTANTS, "description": "pm25, no2 or o3"}


def _tool(name: str, description: str, props: dict[str, Any] | None = None) -> dict[str, Any]:
    props = props or {}
    return {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": props,
            "required": list(props),
            "additionalProperties": False,
        },
        "strict": True,
    }


TOOLS: list[dict[str, Any]] = [
    _tool(
        "search_docs",
        "Search the project documentation (data dictionary, cleaning rules, units, lineage, Gold table "
        "DDL, Fabric setup, refresh, governance). Returns the best matching sections with their source.",
        {"query": {"type": "string", "description": "English keywords, e.g. 'NO2 unit conversion ppb'."}},
    ),
    _tool("get_coverage", "Date ranges loaded for each source, station counts and pollutant units."),
    _tool(
        "trip_summary",
        "Trip KPIs for a period: trips, trips per day, revenue, average fare and total paid, distance, "
        "duration, tip share.",
        {"start": START, "end": END, "service": SERVICE},
    ),
    _tool(
        "trips_monthly",
        "Trips and revenue (USD) per calendar month.",
        {"start": START, "end": END, "service": SERVICE},
    ),
    _tool(
        "trips_by_hour",
        "Average trips per hour of day, separately for weekdays and weekends.",
        {"start": START, "end": END, "service": SERVICE},
    ),
    _tool(
        "top_pickup_zones",
        "Busiest taxi zones by pickups, with borough, revenue and share of all trips.",
        {
            "start": START,
            "end": END,
            "service": SERVICE,
            "limit": {"type": "integer", "description": "How many zones, 1-30."},
        },
    ),
    _tool(
        "trips_by_borough",
        "Trips and revenue per pickup borough.",
        {"start": START, "end": END, "service": SERVICE},
    ),
    _tool(
        "service_breakdown",
        "Trips, market share and average paid per service (yellow, green, Uber, Lyft, other for-hire).",
        {"start": START, "end": END},
    ),
    _tool(
        "air_monthly",
        "One pollutant across the city's regulatory monitors: period average (mean of daily values), "
        "highest day, days over the WHO 24-h guideline, per-month averages, highest and lowest month. "
        "For one day, pass start = end.",
        {"start": START, "end": END, "parameter": POLLUTANT},
    ),
    _tool(
        "air_stations",
        "Stations ranked by average level of one pollutant, with borough, monitor type, hourly maximum "
        "and days measured. Stations with less than half the period's days are left out.",
        {
            "start": START,
            "end": END,
            "parameter": POLLUTANT,
            "limit": {"type": "integer", "description": "How many stations, 1-30."},
        },
    ),
    _tool(
        "traffic_air_correlation",
        "Pearson correlation between daily trips and a pollutant: overall, weekdays only, by hour of "
        "day (trips in that hour vs the pollutant in that hour), by borough and by taxi zone with a "
        "monitor, plus trips on pollution spike days (top 10% days) vs other days.",
        {"start": START, "end": END, "parameter": POLLUTANT, "service": SERVICE},
    ),
    _tool(
        "revenue_usd_eur",
        "Revenue and revenue per trip in USD and EUR at each day's ECB rate, the rate range, and per "
        "month the exchange-rate effect (EUR revenue at daily rates minus at the period's average rate).",
        {"start": START, "end": END, "service": SERVICE},
    ),
    _tool(
        "forecast",
        "Machine-learning forecast of daily trips or revenue (USD) for the next ~3 months after the "
        "last loaded day: monthly totals with an 80% range, the model chosen by backtest and its error, "
        "and how the other scikit-learn models scored. Revenue also comes in EUR at the last ECB rate.",
        {
            "target": {"type": "string", "enum": ["trips", "revenue"], "description": "trips or revenue"},
            "service": SERVICE,
        },
    ),
    _tool(
        "yearly_overview",
        "Per calendar year: trips per day, revenue per day, average PM2.5/NO2/O3, US and euro-area "
        "nominal GDP (current USD) and growth. Partial years are marked by days < 365.",
        {"service": SERVICE},
    ),
]


# --------------------------------------------------------------------------- tool execution


class ToolError(ValueError):
    """Bad tool arguments; reported back to the model so it can correct itself."""


def _r(v: Any, nd: int = 2) -> Any:
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return None
        return round(v, nd) if abs(v) < 1e6 else round(v)
    if isinstance(v, dict):
        return {k: _r(x, nd) for k, x in v.items()}
    if isinstance(v, list):
        return [_r(x, nd) for x in v]
    return v


def _limit(v: Any, default: int, hi: int = 30) -> int:
    try:
        return max(1, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


class AnalyticsTools:
    def __init__(self, analytics: Analytics, docs: DocIndex, forecaster: Any = None):
        self.a = analytics
        self.docs = docs
        self.forecaster = forecaster
        self.handlers: dict[str, Callable[..., Any]] = {
            "search_docs": self.search_docs,
            "get_coverage": self.get_coverage,
            "trip_summary": self.trip_summary,
            "trips_monthly": self.trips_monthly,
            "trips_by_hour": self.trips_by_hour,
            "top_pickup_zones": self.top_pickup_zones,
            "trips_by_borough": self.trips_by_borough,
            "service_breakdown": self.service_breakdown,
            "air_monthly": self.air_monthly,
            "air_stations": self.air_stations,
            "traffic_air_correlation": self.traffic_air_correlation,
            "revenue_usd_eur": self.revenue_usd_eur,
            "forecast": self.forecast,
            "yearly_overview": self.yearly_overview,
        }

    def call(self, name: str, args: dict[str, Any]) -> Any:
        fn = self.handlers.get(name)
        if fn is None:
            raise ToolError(f"Unknown tool {name!r}")
        return _r(fn(**args))

    # ---- argument helpers

    def _range(self, start: str | None, end: str | None) -> tuple[date, date]:
        d0, d1 = self.a.default_range()
        try:
            s = date.fromisoformat(start) if start else d0
            e = date.fromisoformat(end) if end else d1
        except ValueError as exc:
            raise ToolError(f"Dates must be YYYY-MM-DD: {exc}") from None
        if s > e:
            raise ToolError("start must be on or before end")
        # Clamp to loaded data so the model learns the real period from the echo.
        return max(s, d0), min(e, d1)

    @staticmethod
    def _service(service: str | None) -> str:
        service = service or "all"
        if service not in SERVICES:
            raise ToolError(f"service must be one of {SERVICES}")
        return service

    @staticmethod
    def _param(parameter: str) -> str:
        if parameter not in PARAMETERS:
            raise ToolError(f"parameter must be one of {POLLUTANTS}")
        return parameter

    @staticmethod
    def _period(s: date, e: date) -> dict[str, str]:
        return {"start": s.isoformat(), "end": e.isoformat()}

    # ---- tools

    def search_docs(self, query: str) -> dict[str, Any]:
        hits = self.docs.search(query, k=4)
        return {
            "results": [{"source": c.source, "section": c.heading, "text": c.text} for _, c in hits]
            or "No matching section. Try other English keywords."
        }

    def get_coverage(self) -> dict[str, Any]:
        cov = self.a.coverage()
        return {k: v for k, v in cov.items() if k != "parameters"} | {
            "units": {p: v["units"] for p, v in PARAMETERS.items()}
        }

    def trip_summary(self, start: str | None, end: str | None, service: str | None) -> dict[str, Any]:
        s, e = self._range(start, end)
        sv = self._service(service)
        return {"period": self._period(s, e), "service": sv, **self.a.mobility_summary(s, e, sv)}

    def trips_monthly(self, start: str | None, end: str | None, service: str | None) -> dict[str, Any]:
        s, e = self._range(start, end)
        sv = self._service(service)
        return {"period": self._period(s, e), "service": sv, "months": self.a.mobility_monthly(s, e, sv)}

    def trips_by_hour(self, start: str | None, end: str | None, service: str | None) -> dict[str, Any]:
        s, e = self._range(start, end)
        sv = self._service(service)
        rows = [
            {"hour": r["hour"], "weekday_avg": r["weekday"], "weekend_avg": r["weekend"]}
            for r in self.a.mobility_hourly(s, e, sv)
        ]
        peaks = {}
        for key in ("weekday_avg", "weekend_avg"):
            vals = [r for r in rows if r[key] is not None]
            if vals:
                top = max(vals, key=lambda r: r[key])
                peaks[f"busiest_{key.removesuffix('_avg')}_hour"] = top["hour"]
        return {"period": self._period(s, e), "service": sv, **peaks, "hours": rows}

    def top_pickup_zones(self, start: str | None, end: str | None, service: str | None, limit: int) -> dict[str, Any]:
        s, e = self._range(start, end)
        sv = self._service(service)
        rows = self.a.mobility_zones(s, e, _limit(limit, 10), sv)
        return {"period": self._period(s, e), "service": sv, "zones": rows}

    def trips_by_borough(self, start: str | None, end: str | None, service: str | None) -> dict[str, Any]:
        s, e = self._range(start, end)
        sv = self._service(service)
        rows = [r for r in self.a.mobility_boroughs(s, e, sv) if r["borough"] in NYC_BOROUGHS or r["trips"] > 1000]
        return {"period": self._period(s, e), "service": sv, "boroughs": rows}

    def service_breakdown(self, start: str | None, end: str | None) -> dict[str, Any]:
        s, e = self._range(start, end)
        out = self.a.mobility_services(s, e)
        keep = ("service", "name", "trips", "share", "revenue_usd", "avg_total_usd", "avg_distance_mi", "avg_duration_min")
        return {"period": self._period(s, e), "services": [{k: t[k] for k in keep if k in t} for t in out["totals"]]}

    def air_monthly(self, start: str | None, end: str | None, parameter: str) -> dict[str, Any]:
        s, e = self._range(start, end)
        p = self._param(parameter)
        rows = [{"month": r["month"], "value": r["value"]} for r in self.a.air_monthly(s, e) if r["parameter"] == p]
        daily = self.a.air_daily(s, e, p)
        sm = daily["summary"]
        busiest = max((d for d in daily["city"] if d.get("value") is not None), key=lambda d: d["value"], default=None)
        summary: dict[str, Any] = {
            "period_average_of_daily_means": sm["mean"],
            "days_measured": sm["days"],
            "highest_day": {"date": busiest["date"], "value": busiest["value"]} if busiest else None,
            "days_over_who_guideline": sm["days_over_guideline"],
            "who_guideline": PARAMETERS[p]["guideline"],
        }
        if rows:
            summary["highest_month"] = max(rows, key=lambda r: r["value"])
            summary["lowest_month"] = min(rows, key=lambda r: r["value"])
        return {
            "period": self._period(s, e),
            "parameter": p,
            "units": PARAMETERS[p]["units"],
            "measured_at": daily["area_label"],
            "summary": summary,
            "months": rows,
        }

    def air_stations(self, start: str | None, end: str | None, parameter: str, limit: int) -> dict[str, Any]:
        s, e = self._range(start, end)
        p = self._param(parameter)
        min_days = max(1, ((e - s).days + 1) // 2)
        keep = ("name", "borough", "zone", "is_monitor", "provider", "avg_value", "max_hourly", "days")
        rows = [
            {k: r.get(k) for k in keep}
            for r in self.a.air_locations(s, e, p)
            if (r.get("days") or 0) >= min_days and r.get("avg_value") is not None
        ]
        rows.sort(key=lambda r: -r["avg_value"])
        return {
            "period": self._period(s, e),
            "parameter": p,
            "units": PARAMETERS[p]["units"],
            "note": "is_monitor=true means a regulatory monitor; false means a low-cost sensor.",
            "min_days": min_days,
            "stations": rows[: _limit(limit, 10)],
        }

    def traffic_air_correlation(
        self, start: str | None, end: str | None, parameter: str, service: str | None
    ) -> dict[str, Any]:
        s, e = self._range(start, end)
        p = self._param(parameter)
        sv = self._service(service)
        c = self.a.correlation(s, e, p, sv)
        hours = [h for h in c["hours"] if h.get("r") is not None]
        zones = [z for z in c["zones"] if z.get("r") is not None and (z.get("days") or 0) >= 30]
        zones.sort(key=lambda z: -abs(z["r"]))
        return {
            "period": self._period(s, e),
            "parameter": p,
            "units": c["units"],
            "service": sv,
            "measured_at": c["area_label"],
            "r_daily": c["r"],
            "r_weekdays_only": c["r_weekday"],
            "strength": c["strength"],
            "days_paired": c["days_paired"],
            "spike_threshold": c["spike_threshold"],
            "avg_trips_spike_days": c["avg_trips_spike_days"],
            "avg_trips_other_days": c["avg_trips_other_days"],
            "by_hour": [{"hour": h["hour"], "r": h["r"], "avg_trips": h["avg_trips"], "avg_value": h["avg_value"]} for h in hours],
            "by_borough": [b for b in c["boroughs"] if b.get("r") is not None],
            "top_zones_by_abs_r": zones[:8],
        }

    def revenue_usd_eur(self, start: str | None, end: str | None, service: str | None) -> dict[str, Any]:
        s, e = self._range(start, end)
        sv = self._service(service)
        fx = self.a.economy_fx(s, e, sv)
        months = fx["monthly"]
        effects = [m for m in months if m.get("fx_effect_eur") is not None]
        totals: dict[str, Any] = {
            # Computed here so the model never adds up the monthly values itself.
            "fx_effect_eur_total": sum(m["fx_effect_eur"] for m in effects),
            "months_fx_helped": sum(1 for m in effects if m["fx_effect_eur"] > 0),
            "months_fx_hurt": sum(1 for m in effects if m["fx_effect_eur"] < 0),
        }
        if effects:
            best = max(effects, key=lambda m: m["fx_effect_eur"])
            worst = min(effects, key=lambda m: m["fx_effect_eur"])
            totals["largest_gain"] = {"month": best["month"], "fx_effect_eur": best["fx_effect_eur"]}
            totals["largest_loss"] = {"month": worst["month"], "fx_effect_eur": worst["fx_effect_eur"]}
        return {
            "period": self._period(s, e),
            "service": sv,
            "summary": {**fx["summary"], **totals},
            "note": "fx_effect_eur = EUR revenue at daily ECB rates minus EUR revenue at this period's average "
            "rate. Positive = the stronger dollar added euros.",
            "months": months,
        }

    def forecast(self, target: str, service: str | None) -> dict[str, Any]:
        if self.forecaster is None:
            raise ToolError("Forecasting is not available.")
        if target not in ("trips", "revenue"):
            raise ToolError("target must be trips or revenue")
        try:
            r = self.forecaster.run(target, self._service(service))
        except InsufficientHistoryError as exc:
            raise ToolError(str(exc)) from None
        scores = r["backtest"]["scores"]
        return {
            "target": target,
            "unit": r["unit"],
            "service": r["service"],
            "trained_through": r["trained_through"],
            "chosen_model": r["model"]["label"],
            "chosen_model_error": {"mape_pct": scores[0]["mape"], "median_ape_pct": scores[0]["median_ape"]},
            "how_chosen": f"Lowest MAPE when forecasting {r['horizon_days']} days ahead from "
            f"{r['backtest']['folds']} past cutoffs (rolling-origin backtest).",
            "all_models_mape_pct": {s["label"]: s["mape"] for s in scores},
            "range_note": "low/high is an 80% range from the chosen model's backtest errors. Weather "
            "(e.g. snowstorms) and one-off events are not in the model.",
            "monthly": [
                {k: m[k] for k in ("month", "value", "low", "high", "per_day", "complete", "value_eur_at_last_rate") if k in m}
                for m in r["monthly"]
            ],
            **({"usd_per_eur_last": r["usd_per_eur_last"]} if "usd_per_eur_last" in r else {}),
        }

    def yearly_overview(self, service: str | None) -> dict[str, Any]:
        sv = self._service(service)
        return {"service": sv, "years": self.a.economy_yearly(sv)["years"]}


# --------------------------------------------------------------------------- conversation loop


class ResponsesClient(Protocol):
    """The part of `openai.OpenAI` the assistant uses (lets tests pass a fake)."""

    @property
    def responses(self) -> Any: ...


class AssistantNotConfiguredError(RuntimeError):
    pass


@dataclass
class ToolTrace:
    name: str
    arguments: dict[str, Any]
    error: str | None = None


@dataclass
class Answer:
    text: str
    tools: list[ToolTrace] = field(default_factory=list)
    sources: list[dict[str, str]] = field(default_factory=list)
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


def _usage(resp: Any) -> tuple[int, int]:
    u = getattr(resp, "usage", None)
    return (getattr(u, "input_tokens", 0) or 0, getattr(u, "output_tokens", 0) or 0) if u else (0, 0)


class Assistant:
    def __init__(
        self,
        tools: AnalyticsTools,
        client_factory: Callable[[], ResponsesClient] | None,
        model: str,
        effort: str = "low",
        max_rounds: int = 8,
    ):
        self.tools = tools
        self._factory = client_factory
        self._client: ResponsesClient | None = None
        self.model = model
        self.effort = effort
        self.max_rounds = max_rounds

    @property
    def configured(self) -> bool:
        return self._factory is not None

    def _get_client(self) -> ResponsesClient:
        if self._factory is None:
            raise AssistantNotConfiguredError("Set OPENAI_API_KEY in backend/.env to enable the assistant.")
        if self._client is None:
            self._client = self._factory()
        return self._client

    def ask(self, history: list[dict[str, str]]) -> Answer:
        client = self._get_client()
        items: list[Any] = [{"role": m["role"], "content": m["content"]} for m in history]
        answer = Answer(text="", model=self.model)
        seen_sources: set[tuple[str, str]] = set()

        for _ in range(self.max_rounds):
            resp = client.responses.create(
                model=self.model,
                instructions=INSTRUCTIONS,
                input=items,
                tools=TOOLS,
                reasoning={"effort": self.effort},
            )
            i_tok, o_tok = _usage(resp)
            answer.input_tokens += i_tok
            answer.output_tokens += o_tok

            calls = [it for it in resp.output if getattr(it, "type", None) == "function_call"]
            if not calls:
                answer.text = (resp.output_text or "").strip()
                return answer

            items += resp.output
            for call in calls:
                trace = ToolTrace(call.name, {})
                try:
                    args = json.loads(call.arguments or "{}")
                    trace.arguments = args
                    result = self.tools.call(call.name, args)
                except (ToolError, json.JSONDecodeError, TypeError) as exc:
                    trace.error = str(exc)
                    result = {"error": str(exc)}
                except Exception as exc:  # noqa: BLE001 - a failing query must not end the chat
                    log.exception("assistant tool %s failed", call.name)
                    trace.error = "query failed"
                    result = {"error": f"The query failed: {exc}"}
                answer.tools.append(trace)
                if call.name == "search_docs" and isinstance(result, dict) and isinstance(result.get("results"), list):
                    for hit in result["results"]:
                        key = (hit["source"], hit["section"])
                        if key not in seen_sources:
                            seen_sources.add(key)
                            answer.sources.append({"source": hit["source"], "section": hit["section"]})
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": call.call_id,
                        "output": json.dumps(result, ensure_ascii=False, default=str),
                    }
                )

        answer.text = "I could not finish within the tool-call limit. Try a narrower question."
        return answer
