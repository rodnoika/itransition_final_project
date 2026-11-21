import "server-only";
import { api, filters, type Coverage, type Search } from "@/lib/api";

/** Coverage + the effective range for a page (defaults to all taxi data). */
export async function pageContext(searchParams: Promise<Search>) {
  const f = filters(await searchParams);
  const coverage = await api<Coverage>("/api/meta/coverage");
  const first = coverage.taxi.first_date ?? "";
  const last = coverage.taxi.last_date ?? "";
  const start = f.start && f.start >= first && f.start <= last ? f.start : first;
  const end = f.end && f.end <= last && f.end >= start ? f.end : last;
  return {
    coverage, first, last, start, end,
    parameter: f.parameter,
    service: f.service,
    range: { start, end },
    /** range plus the service filter, for the trip endpoints */
    trips: { start, end, service: f.service },
  };
}

export function movingAverage<T extends Record<string, unknown>>(rows: T[], key: keyof T, window = 7) {
  return rows.map((r, i) => {
    const slice = rows.slice(Math.max(0, i - window + 1), i + 1).map((x) => x[key] as number | null);
    const vals = slice.filter((v): v is number => typeof v === "number");
    return { ...r, [`${String(key)}_ma`]: i >= window - 1 && vals.length === window ? vals.reduce((a, b) => a + b, 0) / window : null };
  });
}

export function qs(params: Record<string, string | undefined>) {
  const p = new URLSearchParams(Object.entries(params).filter((e): e is [string, string] => !!e[1]));
  return p.size ? `?${p}` : "";
}
