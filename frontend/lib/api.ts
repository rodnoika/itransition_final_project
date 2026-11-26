import "server-only";

/** Base URL of the FastAPI service, server side only (browser calls go through the /backend rewrite). */
const API_URL = process.env.API_URL ?? "http://127.0.0.1:8000";

export const SERVICE_KEYS = ["all", "yellow", "green", "rideshare"] as const;
export type ServiceFilter = (typeof SERVICE_KEYS)[number];
export const SERVICE_LABELS: Record<ServiceFilter, { tab: string; subject: string; trips: string }> = {
  all: { tab: "All rides", subject: "Cabs, Uber and Lyft", trips: "trips by cab, Uber and Lyft" },
  yellow: { tab: "Yellow cabs", subject: "Yellow cabs", trips: "yellow-cab trips" },
  green: { tab: "Green cabs", subject: "Green cabs", trips: "green-cab trips" },
  rideshare: { tab: "Uber and Lyft", subject: "Uber and Lyft", trips: "Uber and Lyft trips" },
};

export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
    public code?: string,
  ) {
    super(detail);
  }
}

export type Search = Record<string, string | string[] | undefined>;

export async function api<T>(path: string, params: Record<string, string | undefined> = {}): Promise<T> {
  const qs = new URLSearchParams(Object.entries(params).filter((e): e is [string, string] => !!e[1]));
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}${qs.size ? `?${qs}` : ""}`, { cache: "no-store" });
  } catch {
    throw new ApiError(0, `The API at ${API_URL} is not reachable. Start it with: uvicorn app:app --app-dir src`);
  }
  if (!res.ok) {
    let detail = res.statusText;
    let code: string | undefined;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      code = body.code;
    } catch {}
    throw new ApiError(res.status, detail, code);
  }
  return res.json() as Promise<T>;
}

/** Pull the shared filters out of searchParams. */
export function filters(sp: Search) {
  const one = (k: string) => (Array.isArray(sp[k]) ? sp[k]?.[0] : (sp[k] as string | undefined));
  const iso = /^\d{4}-\d{2}-\d{2}$/;
  const start = one("start");
  const end = one("end");
  const parameter = one("parameter");
  const service = one("service");
  return {
    start: start && iso.test(start) ? start : undefined,
    end: end && iso.test(end) ? end : undefined,
    parameter: parameter === "no2" || parameter === "o3" ? parameter : "pm25",
    service: (SERVICE_KEYS as readonly string[]).includes(service ?? "") ? (service as ServiceFilter) : "all",
  } as const;
}

// ----------------------------------------------------------------- response types

export type ForecastTarget = "trips" | "revenue";
export type ModelScore = {
  key: string;
  label: string;
  family: "baseline" | "linear" | "tree" | "hybrid";
  mape: number;
  median_ape: number;
  mae: number;
  fold_mape: number[];
};
export type Forecast = {
  target: ForecastTarget;
  unit: string;
  service: ServiceFilter;
  trained_through: string;
  history_days: number;
  horizon_days: number;
  model: { key: string; label: string; family: string };
  band: { coverage: number; monthly_from_backtest: boolean };
  backtest: { folds: number; test_windows: Range[]; scores: ModelScore[] };
  history: { date: string; value: number }[];
  daily: { date: string; value: number; low: number; high: number }[];
  monthly: {
    month: string;
    value: number;
    low: number;
    high: number;
    per_day: number;
    days: number;
    complete: boolean;
    value_eur_at_last_rate?: number;
  }[];
  usd_per_eur_last?: number;
  /** Same weekdays 52 weeks before the forecast window. */
  last_year: { per_day: number; days: number } | null;
  seconds: number;
};

export type Range = { start: string; end: string };
export type ParamMeta = { label: string; units: string; guideline: number; guideline_label: string };

export type Coverage = {
  backend: "local" | "fabric";
  taxi: { first_date: string | null; last_date: string | null };
  air_quality: { first_date: string | null; last_date: string | null; locations: number; nyc_monitors: number };
  fx: { first_date: string | null; last_date: string | null };
  gdp: { country: string; first_year: number; last_year: number }[];
  parameters: Record<string, ParamMeta>;
};

export type MobilitySummary = {
  range: Range;
  trips: number;
  days: number;
  trips_per_day: number | null;
  revenue_usd: number | null;
  avg_fare_usd: number | null;
  avg_total_usd: number | null;
  avg_distance_mi: number | null;
  avg_duration_min: number | null;
  tip_share: number | null;
};
export type ServiceTotals = {
  service: string;
  name: string;
  group: string;
  trips: number;
  share: number;
  revenue_usd: number;
  avg_total_usd: number;
  avg_fare_usd: number;
  avg_distance_mi: number;
  avg_duration_min: number;
};
export type ServiceBreakdown = { totals: ServiceTotals[]; monthly: Record<string, number | string>[] };
export type DailyTrips = { date: string; is_weekend: boolean; trips: number; revenue_usd: number; avg_fare_usd: number | null };
export type HourRow = { hour: number; weekday: number | null; weekend: number | null };
export type ZoneRow = { zone_id: number; zone: string; borough: string; trips: number; revenue_usd: number; share: number };
export type BoroughRow = { borough: string; trips: number; revenue_usd: number };

/** "nyc": regulatory monitors inside NYC; "metro": no NYC monitor reports it, monitors within 25 km used. */
export type AirScope = { area: "nyc" | "metro"; area_label: string };

export type AirDaily = ParamMeta & AirScope & {
  range: Range;
  parameter: string;
  city: { date: string; value: number; max_hourly: number; stations: number }[];
  by_borough: { date: string; borough: string; value: number }[];
  summary: { days: number; mean: number | null; max_daily: number | null; days_over_guideline: number };
};
export type AirLocation = {
  location_id: number;
  name: string;
  borough: string;
  zone: string | null;
  is_monitor: boolean;
  provider: string;
  lat: number;
  lon: number;
  avg_value: number;
  max_hourly: number;
  days: number;
};

export type ZoneCorrelation = {
  location_id: number;
  station: string;
  zone_id: number;
  zone: string;
  borough: string;
  r: number | null;
  strength: string;
  days: number;
  trips_per_day: number | null;
};

export type Correlation = ParamMeta & AirScope & {
  range: Range;
  parameter: string;
  daily: { date: string; trips: number; value: number | null; is_weekend: boolean; spike: boolean }[];
  r: number | null;
  r_weekday: number | null;
  strength: string;
  days_paired: number;
  spike_threshold: number | null;
  avg_trips_spike_days: number | null;
  avg_trips_other_days: number | null;
  boroughs: { borough: string; r: number | null; strength: string; days: number }[];
  zones: ZoneCorrelation[];
  hours: { hour: number; r: number | null; avg_trips: number | null; avg_value: number | null; days: number }[];
};

export type EconomyFx = {
  range: Range;
  daily: {
    date: string;
    trips: number;
    usd_per_eur: number;
    revenue_usd: number;
    revenue_eur: number;
    per_trip_usd: number;
    per_trip_eur: number;
  }[];
  monthly: {
    month: string;
    trips: number;
    revenue_usd: number;
    revenue_eur: number;
    per_trip_usd: number;
    per_trip_eur: number;
    usd_per_eur: number;
    fx_effect_eur: number;
  }[];
  summary: {
    revenue_usd: number;
    revenue_eur: number;
    per_trip_usd: number | null;
    per_trip_eur: number | null;
    avg_usd_per_eur: number | null;
    min_usd_per_eur: number | null;
    max_usd_per_eur: number | null;
    rate_change_pct: number | null;
  };
};
export type YearRow = {
  year: number;
  days: number;
  trips: number;
  revenue_usd: number;
  trips_per_day: number;
  revenue_per_day_usd: number;
  pm25?: number;
  no2?: number;
  o3?: number;
  gdp_usa?: number;
  gdp_growth_usa?: number;
  gdp_emu?: number;
  gdp_growth_emu?: number;
};
