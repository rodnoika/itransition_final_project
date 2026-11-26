"use client";

import { useCallback, useEffect, useState } from "react";

type Instance = {
  id: string;
  job: string;
  status: string;
  invoke_type: string;
  start_time_utc: string | null;
  end_time_utc: string | null;
  failure_reason: string | null;
  log: string[];
};
type Job = { key: string; label: string; description: string; kind: string; latest: Instance | null; error: string | null };

const ACTIVE = new Set(["NotStarted", "InProgress"]);

const STATUS: Record<string, { label: string; cls: string }> = {
  NotStarted: { label: "Queued", cls: "border-line-strong text-ink-2" },
  InProgress: { label: "Running", cls: "border-eur text-eur" },
  Completed: { label: "Succeeded", cls: "border-ok text-ok" },
  Failed: { label: "Failed", cls: "border-alert text-alert" },
  Cancelled: { label: "Cancelled", cls: "border-line-strong text-ink-3" },
  Deduped: { label: "Skipped (duplicate)", cls: "border-line-strong text-ink-3" },
};

function utc(ts: string | null) {
  if (!ts) return null;
  return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(ts) ? ts : `${ts}Z`);
}

function when(ts: string | null) {
  const d = utc(ts);
  return d ? d.toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "–";
}

function duration(a: string | null, b: string | null) {
  const s = utc(a);
  if (!s) return null;
  const secs = Math.max(0, Math.round(((utc(b) ?? new Date()).getTime() - s.getTime()) / 1000));
  return secs < 90 ? `${secs}s` : `${Math.floor(secs / 60)} min ${secs % 60}s`;
}

function Status({ status }: { status: string }) {
  const s = STATUS[status] ?? { label: status, cls: "border-line-strong text-ink-2" };
  return <span className={`inline-block rounded border px-2 py-0.5 text-[13px] font-semibold ${s.cls}`}>{s.label}</span>;
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/backend${path}`, { cache: "no-store", ...init });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : `Request failed (${res.status})`);
  return body as T;
}

export function JobsBoard() {
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [backend, setBackend] = useState<string>("");
  const [readOnly, setReadOnly] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [history, setHistory] = useState<Instance[]>([]);
  const [starting, setStarting] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const data = await call<{ backend: string; read_only?: boolean; jobs: Job[] }>("/api/jobs");
      setJobs(data.jobs);
      setBackend(data.backend);
      setReadOnly(!!data.read_only);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  const loadHistory = useCallback(async (key: string) => {
    try {
      setHistory((await call<{ rows: Instance[] }>(`/api/jobs/${key}/instances?limit=10`)).rows);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  const anyActive = jobs?.some((j) => j.latest && ACTIVE.has(j.latest.status)) ?? false;

  // Load now, then poll every 3 s while something runs and every 30 s otherwise.
  useEffect(() => {
    const tick = () => {
      refresh();
      if (open) loadHistory(open);
    };
    const first = setTimeout(tick, 0);
    const t = setInterval(tick, anyActive ? 3000 : 30000);
    return () => {
      clearTimeout(first);
      clearInterval(t);
    };
  }, [anyActive, open, refresh, loadHistory]);

  async function run(key: string) {
    setStarting(key);
    try {
      await call(`/api/jobs/${key}/run`, { method: "POST" });
      setOpen(key);
      await Promise.all([refresh(), loadHistory(key)]);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setStarting(null);
    }
  }

  if (!jobs && !error) return <p className="text-ink-3">Loading refresh jobs…</p>;

  return (
    <div className="max-w-4xl">
      {error ? (
        <p role="alert" className="mb-4 rounded-md border border-alert bg-surface px-4 py-3 text-alert">
          {error}
        </p>
      ) : null}
      {readOnly ? (
        <p className="mb-4 max-w-[68ch] rounded-md border border-line-strong bg-surface px-4 py-3 text-[14px] text-ink-2">
          This public demo shows a fixed copy of the data, so refresh jobs are turned off here. In the project, the same
          jobs run daily as a Microsoft Fabric pipeline (Bronze → Silver → Gold).
        </p>
      ) : backend ? (
        <p className="mb-4 text-[14px] text-ink-3">
          {backend === "fabric"
            ? "Jobs run as Microsoft Fabric pipelines and notebooks in your workspace."
            : "Jobs run on this machine and write to backend/data. Dashboards switch to new data as soon as a job succeeds."}
        </p>
      ) : null}
      <ul className="divide-y divide-line border-y border-line">
        {(jobs ?? []).map((j) => {
          const busy = !!j.latest && ACTIVE.has(j.latest.status);
          return (
            <li key={j.key} className="py-5">
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div className="min-w-0 max-w-[60ch]">
                  <h2 className="text-[1.05rem] font-bold">{j.label}</h2>
                  <p className="text-[14px] text-ink-2">{j.description}</p>
                  <p className="mt-2 flex flex-wrap items-center gap-2 text-[13px] text-ink-3">
                    {j.latest ? (
                      <>
                        <Status status={j.latest.status} />
                        <span>
                          Started {when(j.latest.start_time_utc)}
                          {duration(j.latest.start_time_utc, j.latest.end_time_utc)
                            ? `, ${busy ? "running for" : "took"} ${duration(j.latest.start_time_utc, j.latest.end_time_utc)}`
                            : ""}
                        </span>
                      </>
                    ) : (
                      <span>Never run</span>
                    )}
                  </p>
                  {j.latest?.failure_reason ? <p className="mt-1 text-[13px] text-alert">{j.latest.failure_reason}</p> : null}
                  {j.error ? <p className="mt-1 text-[13px] text-alert">{j.error}</p> : null}
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      const next = open === j.key ? null : j.key;
                      setOpen(next);
                      if (next) loadHistory(next);
                    }}
                    aria-expanded={open === j.key}
                    className="rounded border border-line bg-surface px-3 py-1.5 text-[14px] text-ink-2 hover:text-ink"
                  >
                    {open === j.key ? "Hide history" : "History"}
                  </button>
                  {readOnly ? null : (
                    <button
                      type="button"
                      disabled={anyActive || starting !== null}
                      onClick={() => run(j.key)}
                      className="rounded border border-ink bg-ink px-3 py-1.5 text-[14px] font-semibold text-page disabled:opacity-40"
                    >
                      {starting === j.key ? "Starting…" : busy ? "Running…" : "Run now"}
                    </button>
                  )}
                </div>
              </div>
              {open === j.key ? (
                <div className="mt-4 space-y-3">
                  {history.filter((h) => h.job === j.key).length === 0 ? (
                    <p className="text-[14px] text-ink-3">No runs yet.</p>
                  ) : (
                    history
                      .filter((h) => h.job === j.key)
                      .map((h, i) => (
                        <details key={h.id} open={i === 0} className="rounded-md border border-line bg-surface p-3">
                          <summary className="flex cursor-pointer flex-wrap items-center gap-2 text-[14px]">
                            <Status status={h.status} />
                            <span>{when(h.start_time_utc)}</span>
                            <span className="text-ink-3">{duration(h.start_time_utc, h.end_time_utc)}</span>
                            <span className="text-ink-3">{h.invoke_type === "Scheduled" ? "scheduled" : "manual"}</span>
                          </summary>
                          {h.log.length ? (
                            <pre className="mt-3 max-h-72 overflow-auto whitespace-pre-wrap rounded bg-surface-2 p-3 text-[12.5px] leading-relaxed text-ink-2">
                              {h.log.join("\n")}
                            </pre>
                          ) : (
                            <p className="mt-2 text-[13px] text-ink-3">
                              {backend === "fabric" ? "Step logs are in the Fabric monitoring hub." : "No log lines yet."}
                            </p>
                          )}
                        </details>
                      ))
                  )}
                </div>
              ) : null}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
