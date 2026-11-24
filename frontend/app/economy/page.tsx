import type { Metadata } from "next";
import { Suspense } from "react";
import { SignedBars, TimeChart } from "@/components/charts";
import { RangeBar } from "@/components/range-bar";
import { ErrorNotice, Figures, Legend, PageSkeleton, Panel, Question, ServiceTabs } from "@/components/ui";
import { api, SERVICE_LABELS, type EconomyFx, type YearRow } from "@/lib/api";
import { fmt } from "@/lib/format";
import { movingAverage, pageContext } from "@/lib/page-data";

export const metadata: Metadata = { title: "Dollars and euros" };

export default function Page(props: PageProps<"/economy">) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <Economy searchParams={props.searchParams} />
    </Suspense>
  );
}

async function load(searchParams: PageProps<"/economy">["searchParams"]) {
  const ctx = await pageContext(searchParams);
  const [fx, yearly] = await Promise.all([
    api<EconomyFx>("/api/economy/fx", ctx.trips),
    api<{ years: YearRow[] }>("/api/economy/yearly", { service: ctx.service }),
  ]);
  return { ctx, fx, years: yearly.years };
}

async function Economy({ searchParams }: { searchParams: PageProps<"/economy">["searchParams"] }) {
  let d: Awaited<ReturnType<typeof load>>;
  try {
    d = await load(searchParams);
  } catch (e) {
    return <ErrorNotice error={e} />;
  }
  const { ctx, fx, years } = d;
  const s = fx.summary;
  const daily = movingAverage(movingAverage(fx.daily, "per_trip_usd"), "per_trip_eur");
  const biggest = fx.monthly.reduce((a, b) => (Math.abs(b.fx_effect_eur) > Math.abs(a.fx_effect_eur) ? b : a), fx.monthly[0]);
  const hasAir = years.some((y) => y.pm25 !== undefined || y.no2 !== undefined);

  return (
    <>
      <Question
        question="What is a ride worth in euros, and how much does the exchange rate matter?"
        answer={
          <>
            Riders paid {fmt.usd(s.per_trip_usd)} on average for {SERVICE_LABELS[ctx.service].trips}, or {fmt.eur(s.per_trip_eur)} at each day&apos;s ECB rate. The
            dollar moved between {fmt.num(s.min_usd_per_eur, 3)} and {fmt.num(s.max_usd_per_eur, 3)} per euro
            {biggest
              ? `, which moved euro revenue by up to ${fmt.eurCompact(Math.abs(biggest.fx_effect_eur))} in a single month (${fmt.month(biggest.month)}) compared with a constant rate.`
              : "."}
          </>
        }
      >
        <ServiceTabs path="/economy" current={ctx.service} params={ctx.range} />
        <RangeBar key={`${ctx.start}${ctx.end}`} first={ctx.first} last={ctx.last} start={ctx.start} end={ctx.end} />
      </Question>

      <Figures
        items={[
          { label: "Revenue in dollars", value: fmt.usdCompact(s.revenue_usd), tone: "text-usd" },
          { label: "Revenue in euros", value: fmt.eurCompact(s.revenue_eur), tone: "text-eur" },
          { label: "Per trip in dollars", value: fmt.usd(s.per_trip_usd), tone: "text-usd" },
          { label: "Per trip in euros", value: fmt.eur(s.per_trip_eur), tone: "text-eur" },
          { label: "Average dollars per euro", value: fmt.num(s.avg_usd_per_eur, 3) },
          { label: "Rate change in range", value: fmt.signedPct(s.rate_change_pct) },
        ]}
      />

      <div className="grid gap-4 lg:grid-cols-3">
        <Panel
          className="lg:col-span-2"
          title="Average paid per trip, dollars and euros"
          note="7-day averages. The gap between the lines is the exchange rate."
        >
          <Legend
            items={[
              { label: "US dollars", color: "var(--usd)" },
              { label: "Euros", color: "var(--eur)" },
            ]}
          />
          <TimeChart
            data={daily}
            x="date"
            series={[
              { key: "per_trip_usd_ma", label: "US dollars", color: "var(--usd)" },
              { key: "per_trip_eur_ma", label: "Euros", color: "var(--eur)" },
            ]}
            left="usd"
            height={280}
            autoDomain
          />
        </Panel>

        <Panel title="Dollars per euro" note="ECB reference rate; weekends carry Friday's rate.">
          <TimeChart
            data={fx.daily}
            x="date"
            series={[{ key: "usd_per_eur", label: "USD per EUR", color: "var(--eur)" }]}
            left="num3"
            height={280}
            autoDomain
          />
        </Panel>

        <Panel
          className="lg:col-span-3"
          title="Exchange-rate effect on monthly euro revenue"
          note="Euro revenue at each day's rate minus euro revenue at the period's average rate. Above zero, the dollar was stronger than average, so the same dollar takings bought more euros."
        >
          <SignedBars
            data={fx.monthly}
            x="month"
            xKind="month"
            y="fx_effect_eur"
            format="eurCompact"
            pos="var(--usd)"
            neg="var(--eur)"
            height={240}
          />
        </Panel>

        <Panel
          className="lg:col-span-3"
          title="Year by year: taxis, air and the economy"
          note="Partial years are marked. GDP is nominal, in current US dollars (World Bank), so euro-area growth includes currency moves."
        >
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-left text-[14px]">
              <thead className="border-b border-line-strong text-[13px] text-ink-3">
                <tr>
                  <th className="py-2 pr-4 font-semibold">Year</th>
                  <th className="py-2 pr-4 text-right font-semibold">Trips per day</th>
                  <th className="py-2 pr-4 text-right font-semibold">Revenue per day</th>
                  {hasAir ? <th className="py-2 pr-4 text-right font-semibold">PM2.5 (µg/m³)</th> : null}
                  {hasAir ? <th className="py-2 pr-4 text-right font-semibold">NO₂ (ppb)</th> : null}
                  <th className="py-2 pr-4 text-right font-semibold">US GDP</th>
                  <th className="py-2 pr-4 text-right font-semibold">US growth</th>
                  <th className="py-2 pr-4 text-right font-semibold">Euro-area GDP</th>
                  <th className="py-2 text-right font-semibold">Euro-area growth</th>
                </tr>
              </thead>
              <tbody>
                {years.map((y) => (
                  <tr key={y.year} className="border-b border-line last:border-0">
                    <th scope="row" className="py-2.5 pr-4 font-semibold">
                      {y.year}
                      {y.days < 365 ? <span className="ml-1.5 font-normal text-ink-3">{y.days} days</span> : null}
                    </th>
                    <td className="py-2.5 pr-4 text-right text-taxi font-semibold">{fmt.int(y.trips_per_day)}</td>
                    <td className="py-2.5 pr-4 text-right text-usd">{fmt.usdCompact(y.revenue_per_day_usd)}</td>
                    {hasAir ? <td className="py-2.5 pr-4 text-right text-air">{fmt.num(y.pm25)}</td> : null}
                    {hasAir ? <td className="py-2.5 pr-4 text-right text-air">{fmt.num(y.no2)}</td> : null}
                    <td className="py-2.5 pr-4 text-right">{fmt.usdCompact(y.gdp_usa)}</td>
                    <td className="py-2.5 pr-4 text-right">{fmt.signedPct(y.gdp_growth_usa)}</td>
                    <td className="py-2.5 pr-4 text-right">{fmt.usdCompact(y.gdp_emu)}</td>
                    <td className="py-2.5 text-right">{fmt.signedPct(y.gdp_growth_emu)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!years.some((y) => y.gdp_usa !== undefined && y.year === years[years.length - 1].year) ? (
            <p className="mt-3 text-[13px] text-ink-3">The World Bank has not published GDP for the latest year yet.</p>
          ) : null}
        </Panel>
      </div>
    </>
  );
}
