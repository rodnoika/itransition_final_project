import Link from "next/link";
import type { CSSProperties, ReactNode } from "react";
import { ApiError, SERVICE_KEYS, SERVICE_LABELS, type ServiceFilter } from "@/lib/api";
import { Notice } from "./notice";
import { PendingHint } from "./pending-hint";

/** Question-led page header: the analytical question, then the data's answer in one sentence. */
export function Question({ question, answer, children }: { question: string; answer: ReactNode; children?: ReactNode }) {
  return (
    <header className="mb-8 max-w-[68ch]">
      <h1 className="text-[clamp(1.75rem,3.2vw,2.5rem)] font-extrabold leading-[1.1] tracking-[-0.02em] text-balance">
        {question}
      </h1>
      <p className="mt-4 text-[clamp(1.05rem,1.4vw,1.25rem)] leading-relaxed text-ink-2 text-pretty">{answer}</p>
      {children}
    </header>
  );
}

export function Panel({
  title,
  note,
  children,
  className = "",
}: {
  title: string;
  note?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`min-w-0 rounded-md border border-line bg-surface p-4 sm:p-5 ${className}`}>
      <h2 className="text-[15px] font-bold leading-snug">{title}</h2>
      {note ? <p className="mt-0.5 text-[13px] leading-snug text-ink-3">{note}</p> : null}
      <div className="mt-4">{children}</div>
    </section>
  );
}

/** A row of figures separated by rules (not a card grid): the figures are the content. */
export function Figures({ items }: { items: { label: string; value: string; tone?: string }[] }) {
  return (
    <dl
      style={{ "--cols": items.length } as CSSProperties}
      className="mb-8 grid grid-cols-2 gap-x-6 gap-y-4 border-y border-line py-5 sm:grid-cols-3 lg:grid-cols-[repeat(var(--cols),minmax(0,1fr))]"
    >
      {items.map((it) => (
        <div key={it.label}>
          <dt className="text-[13px] text-ink-3">{it.label}</dt>
          <dd className={`mt-0.5 text-[1.6rem] font-bold leading-tight tracking-tight ${it.tone ?? ""}`}>{it.value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Legend({ items }: { items: { label: string; color: string; dashed?: boolean }[] }) {
  return (
    <ul className="mb-3 flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-ink-2">
      {items.map((it) => (
        <li key={it.label} className="flex items-center gap-1.5">
          <span
            aria-hidden
            className="inline-block h-0 w-4 border-t-2"
            style={{ borderColor: it.color, borderStyle: it.dashed ? "dashed" : "solid" }}
          />
          {it.label}
        </li>
      ))}
    </ul>
  );
}

export { Notice };

export function ErrorNotice({ error }: { error: unknown }) {
  if (error instanceof ApiError && error.code === "gold_not_built") {
    return (
      <Notice
        title="No data loaded yet"
        action={
          <Link href="/pipelines" className="font-semibold text-eur underline underline-offset-4">
            Open data refresh
          </Link>
        }
      >
        The warehouse is empty. Run the full refresh to download the source data and build the dashboards.
      </Notice>
    );
  }
  const msg = error instanceof Error ? error.message : String(error);
  return (
    <Notice title="The dashboard could not load its data">
      <p>{msg}</p>
    </Notice>
  );
}

export function PageSkeleton() {
  return (
    <div aria-busy="true" aria-live="polite" className="animate-pulse">
      <span className="sr-only">Loading</span>
      <div className="h-10 w-2/3 max-w-xl rounded bg-surface-2" />
      <div className="mt-4 h-6 w-full max-w-2xl rounded bg-surface-2" />
      <div className="mt-10 grid gap-4 lg:grid-cols-3">
        <div className="h-72 rounded-md bg-surface-2 lg:col-span-2" />
        <div className="h-72 rounded-md bg-surface-2" />
      </div>
    </div>
  );
}

export function Tabs({
  items,
  label = "Pollutant",
  activeClass = "bg-air font-semibold text-surface",
}: {
  items: { href: string; label: string; active: boolean }[];
  label?: string;
  activeClass?: string;
}) {
  return (
    <div role="tablist" aria-label={label} className="mt-6 mr-2 inline-flex flex-wrap rounded-md border border-line bg-surface p-0.5">
      {items.map((it) => (
        <Link
          key={it.href}
          href={it.href}
          role="tab"
          aria-selected={it.active}
          className={`rounded px-3.5 py-1.5 text-[14px] ${it.active ? activeClass : "text-ink-2 hover:text-ink"}`}
        >
          {it.label}
          <PendingHint />
        </Link>
      ))}
    </div>
  );
}

/** All rides / Yellow cabs / Green cabs / Uber and Lyft, keeping the other query params. */
export function ServiceTabs({
  path,
  current,
  params,
}: {
  path: string;
  current: ServiceFilter;
  params: Record<string, string | undefined>;
}) {
  return (
    <Tabs
      label="Trip service"
      activeClass="bg-ink font-semibold text-page"
      items={SERVICE_KEYS.map((key) => {
        const entries: [string, string | undefined][] = Object.entries({
          ...params,
          service: key === "all" ? undefined : key,
        });
        const q = new URLSearchParams(entries.filter((e): e is [string, string] => !!e[1]));
        return { href: `${path}${q.size ? `?${q}` : ""}`, label: SERVICE_LABELS[key].tab, active: key === current };
      })}
    />
  );
}

export function AirEmpty() {
  return (
    <Notice
      title="No air-quality data yet"
      action={
        <Link href="/pipelines" className="font-semibold text-eur underline underline-offset-4">
          Open data refresh
        </Link>
      }
    >
      <p>
        OpenAQ needs an API key. Create one at explore.openaq.org, add <code className="font-semibold">OPENAQ_API_KEY=…</code> to{" "}
        <code className="font-semibold">backend/.env</code>, restart the API, then run the air quality refresh. The first run
        fetches two years of hourly data and takes about 20 minutes because of OpenAQ&apos;s rate limit.
      </p>
    </Notice>
  );
}
