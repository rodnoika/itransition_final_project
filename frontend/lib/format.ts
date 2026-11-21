const nf = (opts: Intl.NumberFormatOptions) => new Intl.NumberFormat("en-US", opts);

const int = nf({ maximumFractionDigits: 0 });
const compact = nf({ notation: "compact", maximumFractionDigits: 1 });
const usd2 = nf({ style: "currency", currency: "USD", maximumFractionDigits: 2 });
const eur2 = nf({ style: "currency", currency: "EUR", maximumFractionDigits: 2 });
const usdC = nf({ style: "currency", currency: "USD", notation: "compact", maximumFractionDigits: 1 });
const eurC = nf({ style: "currency", currency: "EUR", notation: "compact", maximumFractionDigits: 1 });

const dash = "–";
type N = number | null | undefined;
const ok = (v: N): v is number => typeof v === "number" && Number.isFinite(v);

/** Same thresholds as analytics.strength() in the backend. */
export function strength(r: number | null | undefined) {
  if (typeof r !== "number") return "insufficient data";
  const a = Math.abs(r);
  if (a < 0.1) return "negligible";
  return `${a < 0.3 ? "weak" : a < 0.5 ? "moderate" : "strong"} ${r > 0 ? "positive" : "negative"}`;
}

/** Zones need enough pickups and days for a correlation to mean anything. */
export const MIN_ZONE_TRIPS_PER_DAY = 20;
export const MIN_ZONE_DAYS = 30;

export const fmt = {
  int: (v: N) => (ok(v) ? int.format(v) : dash),
  compact: (v: N) => (ok(v) ? compact.format(v) : dash),
  usd: (v: N) => (ok(v) ? usd2.format(v) : dash),
  eur: (v: N) => (ok(v) ? eur2.format(v) : dash),
  usdCompact: (v: N) => (ok(v) ? usdC.format(v) : dash),
  eurCompact: (v: N) => (ok(v) ? eurC.format(v) : dash),
  num: (v: N, digits = 1) => (ok(v) ? v.toFixed(digits) : dash),
  pct: (v: N, digits = 0) => (ok(v) ? `${(v * 100).toFixed(digits)}%` : dash),
  signedPct: (v: N, digits = 1) => (ok(v) ? `${v > 0 ? "+" : ""}${v.toFixed(digits)}%` : dash),
  r: (v: N) => (ok(v) ? `${v >= 0 ? "" : "−"}${Math.abs(v).toFixed(2)}` : dash),
  hour: (h: number) => (h === 0 ? "12 am" : h < 12 ? `${h} am` : h === 12 ? "12 pm" : `${h - 12} pm`),
  date: (iso: string | null | undefined) =>
    iso
      ? new Date(`${iso}T00:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })
      : dash,
  month: (ym: string) =>
    new Date(`${ym}-01T00:00:00`).toLocaleDateString("en-US", { month: "short", year: "numeric" }),
  shortDate: (iso: string) =>
    new Date(`${iso}T00:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" }),
};
