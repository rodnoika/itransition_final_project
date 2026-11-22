import type { Metadata } from "next";
import { Suspense } from "react";
import { RankList, TimeChart } from "@/components/charts";
import { RangeBar } from "@/components/range-bar";
import { ErrorNotice, Figures, Legend, PageSkeleton, Panel, Question, ServiceTabs } from "@/components/ui";
import {
  api,
  SERVICE_LABELS,
  type BoroughRow,
  type DailyTrips,
  type HourRow,
  type MobilitySummary,
  type ServiceBreakdown,
  type ZoneRow,
} from "@/lib/api";
import { fmt } from "@/lib/format";
import { movingAverage, pageContext } from "@/lib/page-data";

export const metadata: Metadata = { title: "Trip demand" };

const SERVICE_COLORS: Record<string, string> = {
  yellow: "var(--taxi)",
  green: "var(--svc-green)",
  uber: "var(--svc-uber)",
  lyft: "var(--svc-lyft)",
  fhv_other: "var(--ink-3)",
};

export default function Page(props: PageProps<"/mobility">) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <Mobility searchParams={props.searchParams} />
    </Suspense>
  );
}

async function load(searchParams: PageProps<"/mobility">["searchParams"]) {
  const ctx = await pageContext(searchParams);
  const [summary, daily, hourly, zones, boroughs, services] = await Promise.all([
    api<MobilitySummary>("/api/mobility/summary", ctx.trips),
    api<{ rows: DailyTrips[] }>("/api/mobility/daily", ctx.trips),
    api<{ rows: HourRow[] }>("/api/mobility/hourly", ctx.trips),
    api<{ rows: ZoneRow[] }>("/api/mobility/zones", { ...ctx.trips, limit: "12" }),
    api<{ rows: BoroughRow[] }>("/api/mobility/boroughs", ctx.trips),
    api<ServiceBreakdown>("/api/mobility/services", ctx.range),
  ]);
  return {
    ctx, summary, services,
    daily: daily.rows, hourly: hourly.rows, zones: zones.rows, boroughs: boroughs.rows,
  };
}

async function Mobility({ searchParams }: { searchParams: PageProps<"/mobility">["searchParams"] }) {
  let d: Awaited<ReturnType<typeof load>>;
  try {
    d = await load(searchParams);
  } catch (e) {
    return <ErrorNotice error={e} />;
  }
  const { ctx, summary: s, hourly, zones, boroughs, services } = d;
  const subject = SERVICE_LABELS[ctx.service].subject;
  const svcKeys = services.totals.map((t) => t.service);
  const rideHail = services.totals.filter((t) => t.group === "Ride-hail").reduce((a, t) => a + t.share, 0);
  const daily = movingAverage(d.daily, "trips");
  const peak = (k: "weekday" | "weekend") => hourly.reduce((a, b) => ((b[k] ?? 0) > (a[k] ?? 0) ? b : a));
  const wd = peak("weekday");
  const we = peak("weekend");
  const busiest = daily.reduce((a, b) => (b.trips > a.trips ? b : a), daily[0]);
  const topZone = zones[0];
  const nycBoroughs = boroughs.filter((b) => !["Unknown", "N/A", "EWR"].includes(b.borough));

  return (
    <>
      <Question
        question="When and where do New Yorkers take cabs, Uber and Lyft?"
        answer={
          <>
            {subject} made {fmt.int(s.trips_per_day)} trips a day between {fmt.date(ctx.start)} and {fmt.date(ctx.end)}
            {ctx.service === "all" ? `, ${fmt.pct(rideHail)} of them by Uber and Lyft` : ""}.
            Weekday demand peaks at {fmt.hour(wd.hour)} and weekend demand at {fmt.hour(we.hour)}.{" "}
            {topZone ? `${topZone.zone} is the busiest pickup zone with ${fmt.pct(topZone.share, 1)} of all trips.` : null}
          </>
        }
      >
        <ServiceTabs path="/mobility" current={ctx.service} params={ctx.range} />
        <RangeBar key={`${ctx.start}${ctx.end}`} first={ctx.first} last={ctx.last} start={ctx.start} end={ctx.end} />
      </Question>

      <Figures
        items={[
          { label: "Trips", value: fmt.compact(s.trips), tone: "text-taxi" },
          { label: ctx.service === "rideshare" ? "Average base fare" : "Average fare", value: fmt.usd(s.avg_fare_usd) },
          { label: "Average total paid", value: fmt.usd(s.avg_total_usd) },
          { label: "Average distance", value: `${fmt.num(s.avg_distance_mi)} mi` },
          { label: "Average ride", value: `${fmt.num(s.avg_duration_min, 0)} min` },
        ]}
      />

      <div className="grid gap-4 lg:grid-cols-3">
        {ctx.service === "all" ? (
          <>
            <Panel
              className="lg:col-span-2"
              title="Trips per month by service"
              note="Uber and Lyft come from TLC's high-volume for-hire trip records."
            >
              <Legend items={services.totals.map((t) => ({ label: t.name, color: SERVICE_COLORS[t.service] ?? "var(--ink-3)" }))} />
              <TimeChart
                data={services.monthly}
                x="month"
                xKind="month"
                series={svcKeys.map((k) => ({
                  key: k,
                  label: services.totals.find((t) => t.service === k)?.name ?? k,
                  color: SERVICE_COLORS[k] ?? "var(--ink-3)",
                  kind: "bar",
                  stack: "trips",
                }))}
                left="compact"
                height={280}
              />
            </Panel>
            <Panel title="Share of trips and average paid">
              <RankList
                format="compact"
                color="var(--taxi)"
                rows={services.totals.map((t) => ({
                  id: t.service,
                  label: t.name,
                  sub: fmt.pct(t.share, 1),
                  value: t.trips,
                  extra: fmt.usd(t.avg_total_usd),
                  color: SERVICE_COLORS[t.service],
                }))}
              />
              <p className="mt-4 text-[13px] text-ink-3">
                Average paid includes tips, tolls and fees. Uber and Lyft fares include the black car fund and sales tax.
              </p>
            </Panel>
          </>
        ) : null}
        <Panel
          className="lg:col-span-3"
          title="Trips per day"
          note={busiest ? `Busiest day: ${fmt.date(busiest.date)} with ${fmt.int(busiest.trips)} trips.` : undefined}
        >
          <Legend
            items={[
              { label: "Daily trips", color: "var(--taxi-soft)" },
              { label: "7-day average", color: "var(--taxi)" },
            ]}
          />
          <TimeChart
            data={daily}
            x="date"
            series={[
              { key: "trips", label: "Daily trips", color: "var(--taxi-soft)", width: 1 },
              { key: "trips_ma", label: "7-day average", color: "var(--taxi)", width: 2.5 },
            ]}
            left="compact"
            height={300}
          />
        </Panel>

        <Panel className="lg:col-span-2" title="Average trips by hour of day" note="Pickups per hour, averaged over the days in range.">
          <Legend
            items={[
              { label: "Monday to Friday", color: "var(--taxi)" },
              { label: "Saturday and Sunday", color: "var(--ink-3)", dashed: true },
            ]}
          />
          <TimeChart
            data={hourly}
            x="hour"
            xKind="hour"
            series={[
              { key: "weekday", label: "Monday to Friday", color: "var(--taxi)" },
              { key: "weekend", label: "Saturday and Sunday", color: "var(--ink-3)", dashed: true },
            ]}
            left="int"
            height={260}
          />
        </Panel>

        <Panel title="Pickups by borough">
          <RankList
            color="var(--taxi)"
            format="compact"
            rows={nycBoroughs.map((b) => ({
              label: b.borough,
              value: b.trips,
              extra: fmt.pct(b.trips / (s.trips || 1), 1),
            }))}
          />
        </Panel>

        <Panel className="lg:col-span-3" title="Busiest pickup zones" note="Revenue is the total paid by riders, including tolls and surcharges.">
          <div className="grid gap-x-10 gap-y-2.5 md:grid-cols-2">
            {[zones.slice(0, 6), zones.slice(6, 12)].map((part, i) => (
              <RankList
                key={i}
                color="var(--taxi)"
                format="compact"
                rows={part.map((z) => ({
                  label: z.zone,
                  sub: z.borough,
                  value: z.trips,
                  extra: fmt.usdCompact(z.revenue_usd),
                }))}
              />
            ))}
          </div>
        </Panel>
      </div>
    </>
  );
}
