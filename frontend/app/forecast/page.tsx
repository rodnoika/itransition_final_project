import type { Metadata } from "next";
import { Suspense } from "react";
import { TimeChart } from "@/components/charts";
import { ErrorNotice, Figures, Legend, Notice, PageSkeleton, Panel, Question, ServiceTabs, Tabs } from "@/components/ui";
import {
  api,
  ApiError,
  filters,
  type Forecast,
  type ForecastTarget,
  type ModelScore,
  type Search,
  type ServiceFilter,
} from "@/lib/api";
import { fmt } from "@/lib/format";
import { qs } from "@/lib/page-data";

export const metadata: Metadata = { title: "Forecast" };

export default function Page(props: PageProps<"/forecast">) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <ForecastPage searchParams={props.searchParams} />
    </Suspense>
  );
}

const FAMILY: Record<ModelScore["family"], string> = {
  baseline: "Rule of thumb",
  linear: "Linear",
  tree: "Trees",
  hybrid: "Linear + trees",
};

const WHO: Record<ServiceFilter, string> = {
  all: "across cabs, Uber and Lyft",
  yellow: "in yellow cabs",
  green: "in green cabs",
  rideshare: "with Uber and Lyft",
};

const MODEL_NOTES: Record<string, string> = {
  last_year: "The value on the same weekday 52 weeks earlier.",
  recent_weekday: "The average of the last four weeks for each weekday.",
  linear: "Least squares on trend, weekday, season and holiday features.",
  ridge: "Linear regression with a small penalty that keeps weights stable.",
  tree: "One tree of yes/no splits on the same features, six levels deep.",
  forest: "Average of 200 trees, each trained on a resample of the days.",
  boosting: "Trees added one at a time, each fixing the previous errors.",
  hybrid: "Ridge for trend and season, then boosted trees on what it misses.",
};

async function ForecastPage({ searchParams }: { searchParams: Promise<Search> }) {
  const sp = await searchParams;
  const { service } = filters(sp);
  const target: ForecastTarget = sp.target === "revenue" ? "revenue" : "trips";
  let f: Forecast;
  try {
    f = await api<Forecast>("/api/forecast", { target, service });
  } catch (e) {
    if (e instanceof ApiError && e.code === "insufficient_history") {
      return (
        <Notice title="Not enough history to forecast">
          <p>{e.message}</p>
        </Notice>
      );
    }
    return <ErrorNotice error={e} />;
  }

  const isRevenue = target === "revenue";
  const money = isRevenue ? fmt.usdCompact : fmt.compact;
  const color = isRevenue ? "var(--usd)" : "var(--taxi)";
  const best = f.backtest.scores[0];
  const baseline = f.backtest.scores.find((s) => s.family === "baseline");
  const complete = f.monthly.filter((m) => m.complete);
  const first = f.daily[0]?.date;
  const last = f.daily[f.daily.length - 1]?.date;
  const avgPerDay = f.daily.reduce((a, r) => a + r.value, 0) / f.daily.length;
  const who = WHO[service];

  const chart = [
    ...f.history.map((h) => ({ date: h.date, actual: h.value })),
    ...f.daily.map((d) => ({ date: d.date, forecast: d.value, band: [d.low, d.high] })),
  ];

  return (
    <>
      <Question
        question={isRevenue ? "How much revenue should we expect next quarter?" : "How many trips should we expect next quarter?"}
        answer={
          <>
            From {fmt.date(first)} to {fmt.date(last)}, the model expects {money(avgPerDay)}
            {isRevenue ? " a day in rider payments" : " trips a day"} {who}
            {f.last_year
              ? `, ${fmt.signedPct((avgPerDay / f.last_year.per_day - 1) * 100)} on the same weeks a year earlier`
              : ""}
            . {best.label} made the smallest errors when we replayed it on {f.backtest.folds} past quarters:{" "}
            {fmt.num(best.mape)}% off on an average day
            {baseline ? `, against ${fmt.num(baseline.mape)}% for the best rule of thumb` : ""}.
          </>
        }
      >
        <Tabs
          label="What to forecast"
          activeClass="bg-ink font-semibold text-page"
          items={(["trips", "revenue"] as const).map((t) => ({
            href: `/forecast${qs({ target: t === "trips" ? undefined : t, service: service === "all" ? undefined : service })}`,
            label: t === "trips" ? "Trips" : "Revenue",
            active: t === target,
          }))}
        />
        <ServiceTabs path="/forecast" current={service} params={{ target: isRevenue ? target : undefined }} />
      </Question>

      <Figures
        items={complete.map((m) => ({
          label: `${fmt.month(m.month)}${isRevenue ? "" : " trips"}`,
          value: money(m.value),
          tone: isRevenue ? "text-usd" : "text-taxi",
        }))}
      />

      <div className="grid gap-4">
        <Panel
          title={isRevenue ? "Revenue per day: last six months and forecast" : "Trips per day: last six months and forecast"}
          note={`Shaded: ${f.band.coverage}% range from the chosen model's own backtest errors. Weather and one-off events are not in the model: on the snowstorm days of January and February 2026, ${isRevenue ? "revenue" : "trips"} fell far below every model's forecast.`}
        >
          <Legend
            items={[
              { label: "Actual", color: "var(--ink-3)" },
              { label: `Forecast (${best.label})`, color, dashed: true },
            ]}
          />
          <TimeChart
            data={chart}
            x="date"
            series={[
              { key: "actual", label: "Actual", color: "var(--ink-3)", width: 1.5 },
              { key: "forecast", label: "Forecast", color, dashed: true },
            ]}
            band={{ key: "band", label: `${f.band.coverage}% range`, color }}
            left={isRevenue ? "usdCompact" : "compact"}
            height={320}
            autoDomain
          />
        </Panel>

        <Panel
          title="Which model forecasts best"
          note={`Each model was trained on the data before a cutoff and asked for the next ${f.horizon_days} days, at ${f.backtest.folds} cutoffs 90 days apart (${f.backtest.test_windows
            .map((w) => fmt.month(w.start.slice(0, 7)))
            .join(", ")}). Error is the mean absolute percentage error over every forecast day. The forecast above uses the winner.`}
        >
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] text-left text-[14px]">
              <thead className="border-b border-line-strong text-[13px] text-ink-3">
                <tr>
                  <th className="py-2 pr-4 font-semibold">Model</th>
                  <th className="py-2 pr-4 font-semibold">Type</th>
                  <th className="py-2 pr-4 text-right font-semibold">Average error</th>
                  <th className="py-2 pr-4 text-right font-semibold">Typical day</th>
                  <th className="py-2 text-right font-semibold">By test quarter</th>
                </tr>
              </thead>
              <tbody>
                {f.backtest.scores.map((s, i) => (
                  <tr key={s.key} className={`border-b border-line last:border-0 ${i === 0 ? "bg-surface-2" : ""}`}>
                    <th scope="row" className="py-2.5 pr-4 align-top font-normal">
                      <span className="font-semibold">{s.label}</span>
                      {i === 0 ? <span className="ml-2 rounded border border-ok px-1.5 text-[12px] font-semibold text-ok">used</span> : null}
                      <span className="block text-[13px] text-ink-3">{MODEL_NOTES[s.key]}</span>
                    </th>
                    <td className="py-2.5 pr-4 align-top text-ink-2">{FAMILY[s.family]}</td>
                    <td className="py-2.5 pr-4 text-right align-top font-semibold">{fmt.num(s.mape)}%</td>
                    <td className="py-2.5 pr-4 text-right align-top text-ink-2">{fmt.num(s.median_ape)}%</td>
                    <td className="py-2.5 text-right align-top text-ink-2 whitespace-nowrap">
                      {s.fold_mape.map((v) => fmt.num(v)).join(" · ")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-3 max-w-[80ch] text-[13px] leading-snug text-ink-3">
            Typical day is the median error, which ignores the few storm days. Logistic regression is not in the list: it predicts the
            probability of a yes/no outcome, not a quantity like trips per day. Linear and ridge regression are its counterparts for numbers.
          </p>
        </Panel>

        <Panel
          title="Forecast by month"
          note={
            f.band.monthly_from_backtest
              ? `Range: ${f.band.coverage}% of past monthly totals fell this close to the backtest forecast.`
              : "Range: sum of the daily ranges, wider than the real uncertainty because daily errors partly cancel out."
          }
        >
          <div className="overflow-x-auto">
            <table className="w-full min-w-[560px] text-left text-[14px]">
              <thead className="border-b border-line-strong text-[13px] text-ink-3">
                <tr>
                  <th className="py-2 pr-4 font-semibold">Month</th>
                  <th className="py-2 pr-4 text-right font-semibold">Forecast</th>
                  <th className="py-2 pr-4 text-right font-semibold">{f.band.coverage}% range</th>
                  <th className="py-2 pr-4 text-right font-semibold">Per day</th>
                  {isRevenue ? <th className="py-2 text-right font-semibold">In euros</th> : null}
                </tr>
              </thead>
              <tbody>
                {f.monthly.map((m) => (
                  <tr key={m.month} className="border-b border-line last:border-0">
                    <th scope="row" className="py-2.5 pr-4 font-semibold">
                      {fmt.month(m.month)}
                      {!m.complete ? <span className="ml-1.5 font-normal text-ink-3">{m.days} days</span> : null}
                    </th>
                    <td className={`py-2.5 pr-4 text-right font-semibold ${isRevenue ? "text-usd" : "text-taxi"}`}>{money(m.value)}</td>
                    <td className="py-2.5 pr-4 text-right text-ink-2">
                      {money(m.low)} – {money(m.high)}
                    </td>
                    <td className="py-2.5 pr-4 text-right">{money(m.per_day)}</td>
                    {isRevenue ? <td className="py-2.5 text-right text-eur">{fmt.eurCompact(m.value_eur_at_last_rate)}</td> : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {isRevenue && f.usd_per_eur_last ? (
            <p className="mt-3 text-[13px] text-ink-3">
              Euros at the last ECB rate, {fmt.num(f.usd_per_eur_last, 4)} dollars per euro. The exchange rate itself is not forecast.
            </p>
          ) : null}
        </Panel>
      </div>
    </>
  );
}
