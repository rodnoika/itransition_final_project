"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState, useTransition, type FormEvent } from "react";

function shift(iso: string, days: number) {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/** Date range filter. Presets count back from the last day with data, not from today. */
export function RangeBar({ first, last, start, end }: { first: string; last: string; start: string; end: string }) {
  const router = useRouter();
  const path = usePathname();
  const sp = useSearchParams();
  const [pending, startTransition] = useTransition();
  const [from, setFrom] = useState(start);
  const [to, setTo] = useState(end);

  const presets = [
    { label: "Last 30 days", start: shift(last, -29) },
    { label: "Last 90 days", start: shift(last, -89) },
    { label: "Last 12 months", start: shift(last, -364) },
    { label: "All data", start: first },
  ].map((p) => ({ ...p, start: p.start < first ? first : p.start }));

  function go(s: string, e: string) {
    const next = new URLSearchParams(sp.toString());
    next.set("start", s);
    next.set("end", e);
    setFrom(s);
    setTo(e);
    startTransition(() => router.push(`${path}?${next}`, { scroll: false }));
  }

  function submit(ev: FormEvent) {
    ev.preventDefault();
    if (from && to && from <= to) go(from, to);
  }

  return (
    <div className="mt-6 flex flex-wrap items-center gap-x-4 gap-y-3" aria-busy={pending}>
      <div className="flex flex-wrap gap-1" role="group" aria-label="Date range presets">
        {presets.map((p) => {
          const active = p.start === start && end === last;
          return (
            <button
              key={p.label}
              type="button"
              onClick={() => go(p.start, last)}
              aria-pressed={active}
              className={`rounded border px-3 py-1.5 text-[14px] ${
                active ? "border-ink bg-ink font-semibold text-page" : "border-line bg-surface text-ink-2 hover:border-line-strong hover:text-ink"
              }`}
            >
              {p.label}
            </button>
          );
        })}
      </div>
      <form onSubmit={submit} className="flex flex-wrap items-center gap-2 text-[14px]">
        <label className="flex items-center gap-1.5 text-ink-3">
          From
          <input
            type="date"
            value={from}
            min={first}
            max={last}
            onChange={(e) => setFrom(e.target.value)}
            className="rounded border border-line bg-surface px-2 py-1 text-ink"
          />
        </label>
        <label className="flex items-center gap-1.5 text-ink-3">
          to
          <input
            type="date"
            value={to}
            min={first}
            max={last}
            onChange={(e) => setTo(e.target.value)}
            className="rounded border border-line bg-surface px-2 py-1 text-ink"
          />
        </label>
        <button
          type="submit"
          disabled={!from || !to || from > to || (from === start && to === end)}
          className="rounded border border-line-strong bg-surface px-3 py-1 font-semibold text-ink disabled:opacity-40"
        >
          Apply
        </button>
        {pending ? (
          <>
            <span className="text-ink-3">Updating…</span>
            <span aria-hidden className="pending-bar" />
          </>
        ) : null}
      </form>
    </div>
  );
}
