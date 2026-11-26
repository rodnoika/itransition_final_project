"use client";

import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from "recharts";
import { fmt } from "@/lib/format";

type Row = Record<string, unknown>;
type Fmt = "int" | "compact" | "usd" | "eur" | "usdCompact" | "eurCompact" | "num1" | "num2" | "num3" | "r";

// Formatters are referenced by name: functions cannot cross the server/client boundary.
const F: Record<Fmt, (v: number) => string> = {
  int: fmt.int,
  compact: fmt.compact,
  usd: fmt.usd,
  eur: fmt.eur,
  usdCompact: fmt.usdCompact,
  eurCompact: fmt.eurCompact,
  num1: (v) => fmt.num(v, 1),
  num2: (v) => fmt.num(v, 2),
  num3: (v) => fmt.num(v, 3),
  r: fmt.r,
};

export type Series = {
  key: string;
  label: string;
  color: string;
  kind?: "line" | "bar";
  stack?: string;
  axis?: "left" | "right";
  dashed?: boolean;
  width?: number;
};

type XFormat = (v: string | number) => string;
const xFormat: Record<"date" | "month" | "hour" | "year", XFormat> = {
  date: (v) => fmt.shortDate(String(v)),
  month: (v) => fmt.month(String(v)),
  hour: (v) => fmt.hour(Number(v)),
  year: (v) => String(v),
};

export function TimeChart({
  data,
  x,
  xKind = "date",
  series,
  left = "compact",
  right,
  reference,
  height = 280,
  autoDomain = false,
  band,
}: {
  data: Row[];
  x: string;
  xKind?: keyof typeof xFormat;
  series: Series[];
  left?: Fmt;
  right?: Fmt;
  reference?: { y: number; label: string; axis?: "left" | "right" };
  height?: number;
  /** Fit the left axis to the data instead of starting at zero (rates, prices). */
  autoDomain?: boolean;
  /** Shaded range on the left axis; data[key] holds [low, high]. */
  band?: { key: string; label: string; color: string };
}) {
  const xf = xFormat[xKind];
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={data} margin={{ top: 8, right: right ? 4 : 12, bottom: 0, left: 0 }}>
          <CartesianGrid vertical={false} />
          <XAxis dataKey={x} tickFormatter={xf} minTickGap={28} tickLine={false} axisLine={{ stroke: "var(--line-strong)" }} />
          <YAxis yAxisId="left" tickFormatter={F[left]} width={56} tickLine={false} axisLine={false} domain={autoDomain ? ["auto", "auto"] : [0, "auto"]} />
          {right ? (
            <YAxis yAxisId="right" orientation="right" tickFormatter={F[right]} width={52} tickLine={false} axisLine={false} />
          ) : null}
          <Tooltip
            labelFormatter={(v) => xf(v as string | number)}
            formatter={(v, name) => {
              const s = series.find((s) => s.label === name);
              const f = s?.axis === "right" && right ? F[right] : F[left];
              if (Array.isArray(v) && v.length === 2) return [`${F[left](Number(v[0]))} – ${F[left](Number(v[1]))}`, name];
              return [typeof v === "number" ? f(v) : String(v ?? "–"), name];
            }}
            // Series colours (e.g. the pale bar fill) can vanish on the tooltip background; the legend names them.
            itemStyle={{ color: "var(--ink)" }}
          />
          {band ? (
            <Area
              yAxisId="left"
              dataKey={band.key}
              name={band.label}
              stroke="none"
              fill={band.color}
              fillOpacity={0.18}
              isAnimationActive={false}
              connectNulls={false}
            />
          ) : null}
          {reference ? (
            <ReferenceLine
              yAxisId={reference.axis ?? "left"}
              y={reference.y}
              stroke="var(--alert)"
              strokeDasharray="4 4"
              label={{ value: reference.label, position: "insideTopRight", fill: "var(--alert)", fontSize: 12 }}
            />
          ) : null}
          {series.map((s) =>
            s.kind === "bar" ? (
              <Bar key={s.key} yAxisId={s.axis ?? "left"} dataKey={s.key} name={s.label} fill={s.color} stackId={s.stack} isAnimationActive={false} />
            ) : (
              <Line
                key={s.key}
                yAxisId={s.axis ?? "left"}
                dataKey={s.key}
                name={s.label}
                stroke={s.color}
                strokeWidth={s.width ?? 2}
                strokeDasharray={s.dashed ? "5 4" : undefined}
                dot={false}
                connectNulls={false}
                isAnimationActive={false}
              />
            ),
          )}
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

/** Signed bars (correlation coefficients, FX effect). Positive and negative get different colours. */
export function SignedBars({
  data,
  x,
  y,
  xKind,
  format = "r",
  pos,
  neg,
  height = 220,
  domain,
}: {
  data: Row[];
  x: string;
  y: string;
  xKind?: keyof typeof xFormat;
  format?: Fmt;
  pos: string;
  neg: string;
  height?: number;
  domain?: [number, number];
}) {
  const xf = xKind ? xFormat[xKind] : undefined;
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
          <CartesianGrid vertical={false} />
          <XAxis dataKey={x} tickFormatter={xf} tickLine={false} interval="preserveStartEnd" axisLine={false} />
          <YAxis tickFormatter={F[format]} width={56} tickLine={false} axisLine={false} domain={domain} />
          <ReferenceLine y={0} stroke="var(--line-strong)" />
          <Tooltip
            labelFormatter={(v) => (xf ? xf(v as string | number) : String(v))}
            formatter={(v) => [typeof v === "number" ? F[format](v) : "–", y === "r" ? "r" : ""]}
            itemStyle={{ color: "var(--ink)" }}
            cursor={{ fill: "var(--surface-2)" }}
          />
          <Bar dataKey={y} isAnimationActive={false}>
            {data.map((d, i) => (
              <Cell key={i} fill={(d[y] as number) >= 0 ? pos : neg} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function Scatterplot({
  data,
  x,
  y,
  xLabel,
  yLabel,
  color,
  highlight,
  height = 280,
}: {
  data: Row[];
  x: string;
  y: string;
  xLabel: string;
  yLabel: string;
  color: string;
  highlight?: { key: string; color: string };
  height?: number;
}) {
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <ScatterChart margin={{ top: 8, right: 12, bottom: 16, left: 0 }}>
          <CartesianGrid />
          <XAxis
            type="number"
            dataKey={x}
            name={xLabel}
            tickFormatter={fmt.compact}
            domain={["auto", "auto"]}
            tickLine={false}
            label={{ value: xLabel, position: "insideBottom", offset: -10, fill: "var(--ink-3)", fontSize: 12 }}
          />
          <YAxis type="number" dataKey={y} name={yLabel} width={56} tickLine={false} domain={["auto", "auto"]} />
          <ZAxis range={[18, 18]} />
          <Tooltip
            cursor={{ strokeDasharray: "3 3", stroke: "var(--ink-3)" }}
            formatter={(v, name) => [typeof v === "number" ? (name === xLabel ? fmt.int(v) : fmt.num(v, 1)) : String(v), name]}
            itemStyle={{ color: "var(--ink)" }}
          />
          <Scatter data={data} isAnimationActive={false}>
            {data.map((d, i) => (
              <Cell key={i} fill={highlight && d[highlight.key] ? highlight.color : color} fillOpacity={0.6} />
            ))}
          </Scatter>
        </ScatterChart>
      </ResponsiveContainer>
    </div>
  );
}

/** Horizontal ranked list drawn in HTML: readable labels, keyboard and screen-reader friendly. */
export function RankList({
  rows,
  color,
  format = "int",
  limit,
}: {
  rows: { id?: string | number; label: string; sub?: string; value: number; extra?: string; color?: string }[];
  color: string;
  format?: Fmt;
  limit?: number;
}) {
  const shown = limit ? rows.slice(0, limit) : rows;
  const max = Math.max(...shown.map((r) => r.value), 0) || 1;
  return (
    <ol className="space-y-2.5">
      {shown.map((r) => (
        <li key={r.id ?? `${r.label}-${r.sub ?? ""}`}>
          <div className="flex items-baseline justify-between gap-3 text-[14px]">
            <span className="min-w-0 truncate">
              <span className="font-semibold">{r.label}</span>
              {r.sub ? <span className="text-ink-3"> {r.sub}</span> : null}
            </span>
            <span className="shrink-0 font-semibold">
              {F[format](r.value)}
              {r.extra ? <span className="ml-2 font-normal text-ink-3">{r.extra}</span> : null}
            </span>
          </div>
          <div className="mt-1 h-1.5 rounded-full bg-surface-2">
            <div className="h-1.5 rounded-full" style={{ width: `${(100 * r.value) / max}%`, background: r.color ?? color }} />
          </div>
        </li>
      ))}
    </ol>
  );
}
