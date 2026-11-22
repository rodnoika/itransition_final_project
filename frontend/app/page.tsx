import Link from "next/link";
import { Suspense } from "react";
import { ErrorNotice, PageSkeleton } from "@/components/ui";
import { api, type Correlation, type EconomyFx, type MobilitySummary, type YearRow } from "@/lib/api";
import { fmt, MIN_ZONE_DAYS, MIN_ZONE_TRIPS_PER_DAY, strength } from "@/lib/format";
import { pageContext } from "@/lib/page-data";

export default function Page(props: PageProps<"/">) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <Overview searchParams={props.searchParams} />
    </Suspense>
  );
}

async function load(searchParams: PageProps<"/">["searchParams"]) {
  const ctx = await pageContext(searchParams);
  const [mob, cor, fx, yearly] = await Promise.all([
    api<MobilitySummary>("/api/mobility/summary", ctx.range),
    api<Correlation>("/api/correlation", { ...ctx.range, parameter: "pm25" }),
    api<EconomyFx>("/api/economy/fx", ctx.range),
    api<{ years: YearRow[] }>("/api/economy/yearly"),
  ]);
  const no2 = await api<Correlation>("/api/correlation", { ...ctx.range, parameter: "no2" });
  return { ctx, mob, cor, no2, fx, years: yearly.years };
}

function Swatch({ colors }: { colors: string[] }) {
  return (
    <span aria-hidden className="mt-2 flex h-3 w-6 shrink-0 overflow-hidden rounded-[2px]">
      {colors.map((c) => (
        <span key={c} className="h-full flex-1" style={{ background: c }} />
      ))}
    </span>
  );
}

async function Overview({ searchParams }: { searchParams: PageProps<"/">["searchParams"] }) {
  let d: Awaited<ReturnType<typeof load>>;
  try {
    d = await load(searchParams);
  } catch (e) {
    return <ErrorNotice error={e} />;
  }
  const { ctx, mob, cor, no2, fx, years } = d;
  const peakHour = (c: Correlation) =>
    c.hours.filter((x) => x.r !== null).sort((x, y) => Math.abs(y.r!) - Math.abs(x.r!))[0];
  const no2Hour = peakHour(no2);
  const hasAir = cor.days_paired >= 3;
  const full = years.filter((y) => y.days >= 365);
  const firstY = years[0];
  const lastY = years[years.length - 1];
  const tripsTrend = firstY && lastY ? (lastY.trips_per_day / firstY.trips_per_day - 1) * 100 : null;
  const range = `?start=${ctx.start}&end=${ctx.end}`;

  const questions = [
    {
      href: `/correlation${range}`,
      colors: ["var(--taxi)", "var(--air)"],
      q: "How does traffic intensity relate to air quality?",
      a: hasAir
        ? `Day to day, hardly at all: daily trips against PM2.5 give r = ${fmt.r(cor.r)} (${cor.strength}) and against NO₂ r = ${fmt.r(no2.r)} (${no2.strength}).`
        : "Waiting for air-quality data. Add an OpenAQ API key and run the air quality refresh.",
    },
    {
      href: `/correlation${range}`,
      colors: ["var(--taxi)", "var(--air)"],
      q: "Which zones and times of day show the strongest link?",
      a: hasAir
        ? (() => {
            const z = cor.zones.filter(
              (x) => x.r !== null && x.days >= MIN_ZONE_DAYS && (x.trips_per_day ?? 0) >= MIN_ZONE_TRIPS_PER_DAY,
            )[0];
            const hourPart = no2Hour
              ? `The clearest link is ${no2Hour.hour >= 6 && no2Hour.hour <= 10 ? "the morning rush" : "by hour"}: trips at ${fmt.hour(no2Hour.hour)} against NO₂ in the same hour give r = ${fmt.r(no2Hour.r)} (${strength(no2Hour.r)})${no2.area === "metro" ? ", measured at the nearest NO₂ monitors, which are in New Jersey" : ""}.`
              : "";
            const zonePart = z
              ? ` Among taxi zones with a PM2.5 monitor, ${z.zone} shows the largest value (r = ${fmt.r(z.r)}, ${strength(z.r)}).`
              : "";
            return `${hourPart}${zonePart}`;
          })()
        : "Needs air-quality data.",
    },
    {
      href: `/economy${range}`,
      colors: ["var(--usd)", "var(--eur)"],
      q: "What is the average revenue per trip in USD and EUR?",
      a: `${fmt.usd(fx.summary.per_trip_usd)} or ${fmt.eur(fx.summary.per_trip_eur)}. The rate ranged from ${fmt.num(fx.summary.min_usd_per_eur, 3)} to ${fmt.num(fx.summary.max_usd_per_eur, 3)} dollars per euro.`,
    },
    {
      href: `/economy${range}`,
      colors: ["var(--taxi)", "var(--usd)", "var(--air)"],
      q: "Is mobility or economic growth coming at the expense of the air?",
      a:
        tripsTrend !== null && firstY && lastY
          ? `Trips per day changed ${fmt.signedPct(tripsTrend)} from ${firstY.year} to ${lastY.year}${
              full.length ? ` while US nominal GDP grew ${fmt.signedPct(full[full.length - 1].gdp_growth_usa)} in ${full[full.length - 1].year}` : ""
            }.${
              hasAir && firstY.pm25 !== undefined && lastY.pm25 !== undefined
                ? ` Average PM2.5 went from ${fmt.num(firstY.pm25)} to ${fmt.num(lastY.pm25)} µg/m³.`
                : hasAir
                  ? ""
                  : " Air-quality trend needs OpenAQ data."
            }`
          : "Not enough years loaded.",
    },
  ];

  return (
    <>
      <header className="mb-10 max-w-[68ch]">
        <h1 className="text-[clamp(2rem,4vw,3rem)] font-extrabold leading-[1.05] tracking-[-0.025em] text-balance">
          {fmt.compact(mob.trips)} rides by cab, Uber and Lyft, the air around them, and what they were worth
        </h1>
        <p className="mt-4 text-[clamp(1.05rem,1.4vw,1.25rem)] leading-relaxed text-ink-2">
          NYC yellow and green cab, Uber and Lyft trips from {fmt.date(ctx.coverage.taxi.first_date)} to {fmt.date(ctx.coverage.taxi.last_date)}, joined
          with OpenAQ air measurements, ECB exchange rates and World Bank GDP. Four questions, answered from the data:
        </p>
      </header>

      <ol className="max-w-4xl divide-y divide-line border-y border-line">
        {questions.map((item) => (
          <li key={item.q}>
            <Link href={item.href} className="group flex gap-4 py-5 hover:bg-surface/60 sm:gap-6 sm:px-2">
              <Swatch colors={item.colors} />
              <span className="min-w-0">
                <span className="block text-[1.15rem] font-bold leading-snug group-hover:underline group-hover:underline-offset-4">
                  {item.q}
                </span>
                <span className="mt-1 block text-ink-2">{item.a}</span>
              </span>
            </Link>
          </li>
        ))}
      </ol>

      <section className="mt-12 max-w-4xl">
        <h2 className="text-[15px] font-bold">What is loaded</h2>
        <dl className="mt-3 grid gap-x-8 gap-y-3 text-[14px] sm:grid-cols-2">
          <div>
            <dt className="text-ink-3">Trips (NYC TLC: yellow, green, Uber, Lyft)</dt>
            <dd>
              {fmt.date(ctx.coverage.taxi.first_date)} to {fmt.date(ctx.coverage.taxi.last_date)}, {fmt.int(mob.trips)} clean trips
            </dd>
          </div>
          <div>
            <dt className="text-ink-3">Air quality (OpenAQ)</dt>
            <dd>
              {ctx.coverage.air_quality.locations
                ? `${ctx.coverage.air_quality.nyc_monitors} regulatory monitors in NYC and ${ctx.coverage.air_quality.locations - ctx.coverage.air_quality.nyc_monitors} other stations nearby, ${fmt.date(ctx.coverage.air_quality.first_date)} to ${fmt.date(ctx.coverage.air_quality.last_date)}`
                : "Not loaded yet"}
            </dd>
          </div>
          <div>
            <dt className="text-ink-3">Exchange rates (ECB)</dt>
            <dd>
              {fmt.date(ctx.coverage.fx.first_date)} to {fmt.date(ctx.coverage.fx.last_date)}
            </dd>
          </div>
          <div>
            <dt className="text-ink-3">GDP (World Bank)</dt>
            <dd>{ctx.coverage.gdp.map((g) => `${g.country === "EMU" ? "Euro area" : g.country} to ${g.last_year}`).join(", ")}</dd>
          </div>
          <div>
            <dt className="text-ink-3">Source</dt>
            <dd>{ctx.coverage.backend === "fabric" ? "Microsoft Fabric warehouse" : "Local warehouse (DuckDB)"}</dd>
          </div>
        </dl>
      </section>
    </>
  );
}
