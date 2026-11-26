"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { PendingHint } from "./pending-hint";

const ITEMS = [
  { href: "/", label: "Overview", swatch: null },
  { href: "/mobility", label: "Trip demand", swatch: "bg-taxi" },
  { href: "/air", label: "Air quality", swatch: "bg-air" },
  { href: "/correlation", label: "Trips vs. air", swatch: "bg-[linear-gradient(90deg,var(--taxi)_50%,var(--air)_50%)]" },
  { href: "/economy", label: "Dollars and euros", swatch: "bg-[linear-gradient(90deg,var(--usd)_50%,var(--eur)_50%)]" },
  { href: "/forecast", label: "Forecast", swatch: "bg-[linear-gradient(90deg,var(--taxi)_50%,var(--usd)_50%)]" },
  { href: "/assistant", label: "Ask the data", swatch: "bg-ink-3" },
  { href: "/pipelines", label: "Data refresh", swatch: "bg-line-strong" },
] as const;

function Links() {
  const path = usePathname();
  const sp = useSearchParams();
  // Carry the date range and service filter between dashboards; drop page-specific params.
  const carry = (keys: string[]) => {
    const keep = new URLSearchParams();
    for (const k of keys) {
      const v = sp.get(k);
      if (v) keep.set(k, v);
    }
    return keep.size ? `?${keep}` : "";
  };
  const qs = carry(["start", "end", "service"]);
  const rangeOnly = carry(["start", "end"]);
  const serviceOnly = carry(["service"]);
  return (
    <ul className="flex gap-1 overflow-x-auto md:flex-col md:gap-0.5 md:overflow-visible">
      {ITEMS.map((it) => {
        const active = it.href === "/" ? path === "/" : path.startsWith(it.href);
        // The air page has no service filter; the forecast always starts after the last loaded day.
        const linkQs = it.href === "/air" ? rangeOnly : it.href === "/forecast" ? serviceOnly : qs;
        return (
          <li key={it.href} className="shrink-0">
            <Link
              href={it.href === "/pipelines" || it.href === "/assistant" ? it.href : `${it.href}${linkQs}`}
              aria-current={active ? "page" : undefined}
              className={`flex items-center gap-2.5 rounded px-3 py-2 text-[15px] transition-colors ${
                active ? "bg-surface font-semibold text-ink" : "text-ink-2 hover:bg-surface-2 hover:text-ink"
              }`}
            >
              <span aria-hidden className={`size-2.5 shrink-0 rounded-[2px] ${it.swatch ?? "border border-ink-3"}`} />
              {it.label}
              <PendingHint />
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

export function Nav() {
  return (
    <nav
      aria-label="Dashboards"
      className="border-b border-line px-4 py-3 md:sticky md:top-0 md:h-dvh md:w-60 md:shrink-0 md:border-b-0 md:border-r md:px-4 md:py-10"
    >
      <Link href="/" className="mb-3 block px-3 md:mb-8">
        <span className="block text-[17px] font-extrabold leading-tight tracking-tight">NYC mobility, air and money</span>
        <span className="mt-1 hidden text-[13px] text-ink-3 md:block">Taxi trips, OpenAQ, ECB and World Bank data</span>
      </Link>
      <Suspense fallback={<div className="h-9" />}>
        <Links />
      </Suspense>
    </nav>
  );
}
