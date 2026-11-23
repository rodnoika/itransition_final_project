import type { Metadata } from "next";
import { Suspense } from "react";
import { RankList, TimeChart } from "@/components/charts";
import { RangeBar } from "@/components/range-bar";
import { AirEmpty, ErrorNotice, Figures, Legend, PageSkeleton, Panel, Question, Tabs } from "@/components/ui";
import { api, type AirDaily, type AirLocation } from "@/lib/api";
import { fmt } from "@/lib/format";
import { movingAverage, pageContext, qs } from "@/lib/page-data";

export const metadata: Metadata = { title: "Air quality" };

const BOROUGH_COLORS: Record<string, string> = {
  Manhattan: "var(--air)",
  Brooklyn: "var(--eur)",
  Queens: "var(--usd)",
  Bronx: "var(--taxi)",
  "Staten Island": "var(--ink-3)",
};

export default function Page(props: PageProps<"/air">) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <Air searchParams={props.searchParams} />
    </Suspense>
  );
}

async function load(searchParams: PageProps<"/air">["searchParams"]) {
  const ctx = await pageContext(searchParams);
  const p = { ...ctx.range, parameter: ctx.parameter };
  const [daily, hourly, locations] = await Promise.all([
    api<AirDaily>("/api/air/daily", p),
    api<{ rows: { hour: number; value: number }[] }>("/api/air/hourly", p),
    api<{ rows: AirLocation[] }>("/api/air/locations", p),
  ]);
  return { ctx, daily, hourly: hourly.rows, locations: locations.rows };
}

async function Air({ searchParams }: { searchParams: PageProps<"/air">["searchParams"] }) {
  let d: Awaited<ReturnType<typeof load>>;
  try {
    d = await load(searchParams);
  } catch (e) {
    return <ErrorNotice error={e} />;
  }
  const { ctx, daily, hourly, locations } = d;
  const meta = ctx.coverage.parameters;
  const label = daily.label;
  const units = daily.units;
  const s = daily.summary;
  const header = (answer: React.ReactNode) => (
    <Question question="Where and when is New York's air at its worst?" answer={answer}>
      <Tabs
        items={Object.entries(meta).map(([key, m]) => ({
          href: `/air${qs({ ...ctx.range, parameter: key })}`,
          label: m.label,
          active: key === ctx.parameter,
        }))}
      />
      <RangeBar key={`${ctx.start}${ctx.end}`} first={ctx.first} last={ctx.last} start={ctx.start} end={ctx.end} />
    </Question>
  );

  if (!daily.city.length) {
    return (
      <>
        {header(`No ${label} measurements are loaded for this period.`)}
        <AirEmpty />
      </>
    );
  }

  // A station that ran for only part of the range (one season, say) cannot be compared fairly.
  const minDays = Math.ceil(s.days / 2);
  const allMonitors = locations.filter((l) => l.is_monitor);
  const monitors = allMonitors.filter((l) => l.days >= minDays);
  const partial = allMonitors.filter((l) => l.days < minDays);
  const nycMonitors = allMonitors.filter((l) => l.borough !== "Outside NYC");
  const sensors = locations.filter((l) => !l.is_monitor);
  const worst = (daily.area === "nyc" ? monitors.filter((l) => l.borough !== "Outside NYC") : monitors)[0];
  const peakHour = hourly.reduce((a, b) => (b.value > a.value ? b : a), hourly[0]);
  const city = movingAverage(daily.city, "value");
  const boroughs = [...new Set(daily.by_borough.map((r) => r.borough))].filter((b) => b !== "Outside NYC");
  const byDate = new Map<string, Record<string, number | string>>();
  for (const r of daily.by_borough) {
    if (r.borough === "Outside NYC") continue;
    const row = byDate.get(r.date) ?? { date: r.date };
    row[r.borough] = r.value;
    byDate.set(r.date, row);
  }
  // 7-day averages per borough: five daily lines on one chart are unreadable.
  const boroughSeries = boroughs.reduce(
    (rows, b) => movingAverage(rows, b).map((r) => ({ ...r, [b]: r[`${b}_ma`] ?? null })),
    [...byDate.values()].sort((a, b) => String(a.date).localeCompare(String(b.date))) as Record<string, unknown>[],
  );
  const monthly = new Map<string, { month: string; sum: number; n: number }>();
  for (const r of daily.city) {
    const m = r.date.slice(0, 7);
    const acc = monthly.get(m) ?? { month: m, sum: 0, n: 0 };
    acc.sum += r.value;
    acc.n += 1;
    monthly.set(m, acc);
  }

  return (
    <>
      {header(
        <>
          {daily.area === "nyc"
            ? `NYC's regulatory monitors averaged ${fmt.num(s.mean)} ${units} of ${label}`
            : `No monitor inside NYC reports ${label} to OpenAQ. Monitors within 25 km of Manhattan, outside the city, averaged ${fmt.num(s.mean)} ${units}`}{" "}
          between {fmt.date(ctx.start)} and {fmt.date(ctx.end)}. {s.days_over_guideline} of {s.days} days were above the{" "}
          {daily.guideline_label} of {daily.guideline} {units}.{" "}
          {worst ? `${worst.name} (${worst.zone ?? worst.borough}) recorded the highest average.` : null} Levels peak around{" "}
          {fmt.hour(peakHour.hour)}.
        </>,
      )}

      <Figures
        items={[
          { label: `Average ${label}`, value: `${fmt.num(s.mean)} ${units}`, tone: "text-air" },
          { label: "Worst day", value: `${fmt.num(s.max_daily)} ${units}` },
          { label: "Days above guideline", value: `${s.days_over_guideline} of ${s.days}` },
          { label: "Monitors in NYC", value: String(nycMonitors.length) },
          { label: "Low-cost sensors (not averaged)", value: String(sensors.length) },
        ]}
      />

      <div className="grid gap-4 lg:grid-cols-3">
        <Panel className="lg:col-span-3" title={daily.area === "nyc" ? `Daily ${label} across NYC monitors` : `Daily ${label} at monitors near NYC`}
          note={`Mean of station daily averages, ${units}. Based on ${daily.area_label}.`}>
          <Legend
            items={[
              { label: "Daily average", color: "var(--air-soft)" },
              { label: "7-day average", color: "var(--air)" },
              { label: daily.guideline_label, color: "var(--alert)", dashed: true },
            ]}
          />
          <TimeChart
            data={city}
            x="date"
            series={[
              { key: "value", label: "Daily average", color: "var(--air-soft)", width: 1 },
              { key: "value_ma", label: "7-day average", color: "var(--air)", width: 2.5 },
            ]}
            left="num1"
            reference={{ y: daily.guideline, label: "guideline" }}
            height={300}
          />
        </Panel>

        <Panel className="lg:col-span-2" title={`${label} by borough`} note="7-day averages. Regulatory monitors, placed by the taxi zone that contains them.">
          {boroughs.length ? (
            <>
              <Legend items={boroughs.map((b) => ({ label: b, color: BOROUGH_COLORS[b] ?? "var(--ink-3)" }))} />
              <TimeChart
                data={boroughSeries}
                x="date"
                series={boroughs.map((b) => ({ key: b, label: b, color: BOROUGH_COLORS[b] ?? "var(--ink-3)", width: 1.25 }))}
                left="num1"
                height={260}
              />
            </>
          ) : (
            <p className="text-[14px] text-ink-3">No regulatory monitor inside NYC reports {label}.</p>
          )}
        </Panel>

        <Panel title="Average by hour of day" note={`Local time, ${daily.area === "nyc" ? "NYC monitors" : "monitors near NYC"}.`}>
          <TimeChart
            data={hourly}
            x="hour"
            xKind="hour"
            series={[{ key: "value", label: label, color: "var(--air)" }]}
            left="num1"
            height={260}
          />
        </Panel>

        <Panel
          className="lg:col-span-2"
          title="Stations ranked by average level"
          note="Regulatory monitors first. Low-cost sensors read less accurately and many ran for only part of the period, so compare them with care."
        >
          <RankList
            color="var(--air)"
            format="num1"
            rows={monitors.slice(0, 10).map((l) => ({
              id: l.location_id,
              label: l.name,
              sub: l.zone ? `${l.zone}, ${l.borough}` : l.borough,
              value: l.avg_value,
              extra: `${l.days} days`,
            }))}
          />
          {partial.length ? (
            <details className="mt-5 text-[14px]">
              <summary className="cursor-pointer text-ink-2">
                Show {partial.length} monitors with data on fewer than {minDays} days
              </summary>
              <div className="mt-3">
                <RankList
                  color="var(--air-soft)"
                  format="num1"
                  rows={partial.map((l) => ({
                    id: l.location_id,
                    label: l.name,
                    sub: l.zone ? `${l.zone}, ${l.borough}` : l.borough,
                    value: l.avg_value,
                    extra: `${l.days} days`,
                  }))}
                />
              </div>
            </details>
          ) : null}
          {sensors.length ? (
            <details className="mt-3 text-[14px]">
              <summary className="cursor-pointer text-ink-2">Show {sensors.length} low-cost sensors</summary>
              <div className="mt-3">
                <RankList
                  color="var(--air-soft)"
                  format="num1"
                  rows={sensors.map((l) => ({
                    id: l.location_id,
                    label: l.name,
                    sub: `${l.provider}, ${l.zone ?? l.borough}`,
                    value: l.avg_value,
                    extra: `${l.days} days`,
                  }))}
                />
              </div>
            </details>
          ) : null}
        </Panel>

        <Panel title="Monthly average">
          <TimeChart
            data={[...monthly.values()].map((m) => ({ month: m.month, value: m.sum / m.n }))}
            x="month"
            xKind="month"
            series={[{ key: "value", label: label, color: "var(--air)", kind: "bar" }]}
            left="num1"
            height={260}
          />
        </Panel>
      </div>
    </>
  );
}
