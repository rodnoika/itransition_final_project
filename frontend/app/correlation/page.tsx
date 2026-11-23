import type { Metadata } from "next";
import { Suspense } from "react";
import { Scatterplot, SignedBars, TimeChart } from "@/components/charts";
import { RangeBar } from "@/components/range-bar";
import { AirEmpty, ErrorNotice, Figures, Legend, PageSkeleton, Panel, Question, ServiceTabs, Tabs } from "@/components/ui";
import { api, SERVICE_LABELS, type Correlation, type ZoneCorrelation } from "@/lib/api";
import { fmt, MIN_ZONE_DAYS, MIN_ZONE_TRIPS_PER_DAY, strength } from "@/lib/format";
import { pageContext, qs } from "@/lib/page-data";

export const metadata: Metadata = { title: "Trips vs. air" };

export default function Page(props: PageProps<"/correlation">) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <CorrelationView searchParams={props.searchParams} />
    </Suspense>
  );
}

async function load(searchParams: PageProps<"/correlation">["searchParams"]) {
  const ctx = await pageContext(searchParams);
  const c = await api<Correlation>("/api/correlation", { ...ctx.trips, parameter: ctx.parameter });
  return { ctx, c };
}

async function CorrelationView({ searchParams }: { searchParams: PageProps<"/correlation">["searchParams"] }) {
  let d: Awaited<ReturnType<typeof load>>;
  try {
    d = await load(searchParams);
  } catch (e) {
    return <ErrorNotice error={e} />;
  }
  const { ctx, c } = d;
  const label = c.label;
  const header = (answer: React.ReactNode) => (
    <Question question="Do busier traffic days mean dirtier air?" answer={answer}>
      <Tabs
        items={Object.entries(ctx.coverage.parameters).map(([key, m]) => ({
          href: `/correlation${qs({ ...ctx.range, parameter: key, service: ctx.service === "all" ? undefined : ctx.service })}`,
          label: m.label,
          active: key === ctx.parameter,
        }))}
      />
      <ServiceTabs path="/correlation" current={ctx.service} params={{ ...ctx.range, parameter: ctx.parameter }} />
      <RangeBar key={`${ctx.start}${ctx.end}`} first={ctx.first} last={ctx.last} start={ctx.start} end={ctx.end} />
    </Question>
  );

  if (c.days_paired < 3) {
    return (
      <>
        {header(`Comparing trips with ${label} needs air-quality data, and none is loaded for this period.`)}
        <AirEmpty />
      </>
    );
  }

  const ranked = c.boroughs.filter((b) => b.r !== null).sort((a, b) => Math.abs(b.r!) - Math.abs(a.r!));
  const strongestBorough = ranked[0];
  const usable = (z: ZoneCorrelation) =>
    z.r !== null && z.days >= MIN_ZONE_DAYS && (z.trips_per_day ?? 0) >= MIN_ZONE_TRIPS_PER_DAY;
  const strongestZone = c.zones.filter(usable)[0];
  const hours = c.hours.filter((h) => h.r !== null);
  const strongestHour = hours.reduce((a, b) => (Math.abs(b.r!) > Math.abs(a.r!) ? b : a), hours[0]);
  const spikeGap =
    c.avg_trips_spike_days && c.avg_trips_other_days ? (c.avg_trips_spike_days / c.avg_trips_other_days - 1) * 100 : null;

  return (
    <>
      {header(
        <>
          Daily {SERVICE_LABELS[ctx.service].trips} and {label} have a {c.strength} relationship (r = {fmt.r(c.r)} over {c.days_paired} days
          {c.r_weekday !== null ? `; ${fmt.r(c.r_weekday)} on weekdays only` : ""}).{" "}
          {spikeGap !== null
            ? `On the worst 10% of days for ${label} there were ${fmt.num(Math.abs(spikeGap), 1)}% ${spikeGap >= 0 ? "more" : "fewer"} trips than on other days. `
            : null}
          {c.area === "metro" ? `No monitor inside NYC reports ${label}, so this compares NYC trips with monitors in nearby New Jersey. ` : null}
          {strongestZone
            ? `Among taxi zones with a monitor, the largest correlation is in ${strongestZone.zone} (r = ${fmt.r(strongestZone.r)}, ${strength(strongestZone.r)}). `
            : strongestBorough
              ? `Among boroughs, the largest correlation is in ${strongestBorough.borough} (r = ${fmt.r(strongestBorough.r)}, ${strength(strongestBorough.r)}). `
              : null}
          {strongestHour
            ? `By hour of day, it peaks at ${fmt.hour(strongestHour.hour)} (r = ${fmt.r(strongestHour.r)}, ${strength(strongestHour.r)}).`
            : null}
        </>,
      )}

      <Figures
        items={[
          { label: "Correlation, all days", value: fmt.r(c.r) },
          { label: "Weekdays only", value: fmt.r(c.r_weekday) },
          { label: "Days compared", value: fmt.int(c.days_paired) },
          { label: `Spike threshold (worst 10%)`, value: `${fmt.num(c.spike_threshold)} ${c.units}`, tone: "text-air" },
          { label: "Trips on spike days", value: fmt.signedPct(spikeGap), tone: "text-taxi" },
        ]}
      />

      <div className="grid gap-4 lg:grid-cols-3">
        <Panel
          className="lg:col-span-3"
          title={`Trips per day against daily ${label}`}
          note={`Bars are taxi trips (left axis). The line is the daily average across ${c.area_label} (right axis).`}
        >
          <Legend
            items={[
              { label: "Trips", color: "var(--taxi-soft)" },
              { label: `${label} (${c.units})`, color: "var(--air)" },
            ]}
          />
          <TimeChart
            data={c.daily}
            x="date"
            series={[
              { key: "trips", label: "Trips", color: "var(--taxi-soft)", kind: "bar" },
              { key: "value", label: `${label} (${c.units})`, color: "var(--air)", axis: "right", width: 1.75 },
            ]}
            left="compact"
            right="num1"
            height={320}
          />
        </Panel>

        <Panel title="Each dot is one day" note="Spike days (worst 10%) in violet.">
          <Scatterplot
            data={c.daily.filter((x) => x.value !== null)}
            x="trips"
            y="value"
            xLabel="Trips"
            yLabel={label}
            color="var(--taxi)"
            highlight={{ key: "spike", color: "var(--air)" }}
            height={300}
          />
        </Panel>

        <Panel title="Correlation by borough" note="Pickups in the borough against regulatory monitors in the borough.">
          <SignedBars
            data={c.boroughs.map((b) => ({ borough: b.borough, r: b.r ?? 0 }))}
            x="borough"
            y="r"
            pos="var(--air)"
            neg="var(--ink-3)"
            domain={[-1, 1]}
            height={300}
          />
        </Panel>

        <Panel title="Correlation by hour of day" note="For each hour: trips in that hour against the pollutant in that hour, across days.">
          <SignedBars data={c.hours.map((h) => ({ hour: h.hour, r: h.r ?? 0 }))} x="hour" xKind="hour" y="r" pos="var(--air)" neg="var(--ink-3)" domain={[-1, 1]} height={300} />
        </Panel>

        <Panel
          className="lg:col-span-3"
          title="Correlation by taxi zone"
          note={`Each regulatory monitor inside NYC against taxi pickups in the zone that contains it. Zones with fewer than ${MIN_ZONE_TRIPS_PER_DAY} pickups a day (for the selected service) are marked: their r is noise.`}
        >
          {c.zones.length ? (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[640px] text-left text-[14px]">
                <thead className="border-b border-line-strong text-[13px] text-ink-3">
                  <tr>
                    <th className="py-2 pr-4 font-semibold">Taxi zone</th>
                    <th className="py-2 pr-4 font-semibold">Monitor</th>
                    <th className="py-2 pr-4 text-right font-semibold">Pickups per day</th>
                    <th className="py-2 pr-4 text-right font-semibold">Days</th>
                    <th className="py-2 pr-4 text-right font-semibold">r</th>
                    <th className="py-2 font-semibold">Relationship</th>
                  </tr>
                </thead>
                <tbody>
                  {c.zones.map((z) => (
                    <tr key={z.location_id} className="border-b border-line last:border-0">
                      <th scope="row" className="py-2.5 pr-4 font-semibold">
                        {z.zone} <span className="font-normal text-ink-3">{z.borough}</span>
                      </th>
                      <td className="py-2.5 pr-4 text-ink-2">{z.station}</td>
                      <td className="py-2.5 pr-4 text-right text-taxi font-semibold">{fmt.int(z.trips_per_day)}</td>
                      <td className="py-2.5 pr-4 text-right">{z.days}</td>
                      <td className="py-2.5 pr-4 text-right font-semibold text-air">{fmt.r(z.r)}</td>
                      <td className="py-2.5 text-ink-2">
                        {z.days < MIN_ZONE_DAYS
                          ? "too few days"
                          : (z.trips_per_day ?? 0) < MIN_ZONE_TRIPS_PER_DAY
                            ? "too few pickups"
                            : z.strength}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-[14px] text-ink-3">No regulatory monitor inside NYC reports {label}.</p>
          )}
        </Panel>
      </div>

      <p className="mt-6 max-w-[68ch] text-[13px] leading-relaxed text-ink-3">
        Correlation does not show cause. Weather drives both taxi demand and pollution (rain raises trips and washes out
        particles; heat raises ozone), so read these numbers as a starting point for analysis, not a policy finding.
      </p>
    </>
  );
}
