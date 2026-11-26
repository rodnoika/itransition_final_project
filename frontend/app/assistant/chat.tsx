"use client";

import { Fragment, useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { Notice } from "@/components/notice";

type ToolTrace = { name: string; arguments: Record<string, unknown>; error: string | null };
type Source = { source: string; section: string };
type Reply = {
  text: string;
  tools: ToolTrace[];
  sources: Source[];
  model: string;
  input_tokens: number;
  output_tokens: number;
};
type Message = { role: "user"; content: string } | ({ role: "assistant"; content: string } & Omit<Reply, "text">);
type Status = { configured: boolean; model: string; requests_per_hour?: number | null };

const HISTORY_LIMIT = 20;

const TOOL_LABELS: Record<string, string> = {
  search_docs: "project docs",
  get_coverage: "loaded periods",
  trip_summary: "trip totals",
  trips_monthly: "trips by month",
  trips_by_hour: "trips by hour",
  top_pickup_zones: "busiest zones",
  trips_by_borough: "trips by borough",
  service_breakdown: "services",
  air_monthly: "air by month",
  air_stations: "station ranking",
  traffic_air_correlation: "trips vs. air",
  revenue_usd_eur: "dollars and euros",
  yearly_overview: "year by year",
};

const SUGGESTIONS = [
  "At which hour is the link between trips and NO₂ strongest?",
  "How much did the exchange rate move euro revenue in 2025?",
  "What are the five busiest pickup zones for Uber and Lyft?",
  "How is NO₂ converted to ppb, and why?",
];

async function post<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(`/backend${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = typeof data.detail === "string" ? data.detail : `Request failed (${res.status})`;
    throw new Error(detail);
  }
  return data as T;
}

/** Bold (**x**) inside one line of text. */
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") ? <strong key={i}>{part.slice(2, -2)}</strong> : <Fragment key={i}>{part}</Fragment>,
  );
}

/** Paragraphs and "- " bullet lists; the assistant is told to use nothing else. */
function RichText({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  let list: string[] = [];
  let para: string[] = [];
  const flushList = () => {
    if (list.length)
      blocks.push(
        <ul key={blocks.length} className="ml-5 list-disc space-y-1 marker:text-ink-3">
          {list.map((li, i) => (
            <li key={i}>{inline(li)}</li>
          ))}
        </ul>,
      );
    list = [];
  };
  const flushPara = () => {
    if (para.length) blocks.push(<p key={blocks.length}>{inline(para.join(" "))}</p>);
    para = [];
  };
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    const bullet = line.match(/^(?:[-*•]|\d+[.)])\s+(.*)/);
    if (bullet) {
      flushPara();
      list.push(bullet[1]);
    } else if (!line) {
      flushPara();
      flushList();
    } else {
      flushList();
      para.push(line);
    }
  }
  flushPara();
  flushList();
  return <div className="space-y-3">{blocks}</div>;
}

function Used({ m }: { m: Extract<Message, { role: "assistant" }> }) {
  const tools = [...new Set(m.tools.map((t) => TOOL_LABELS[t.name] ?? t.name))];
  if (!tools.length && !m.sources.length) return null;
  return (
    <div className="mt-3 border-t border-line pt-2 text-[13px] leading-snug text-ink-3">
      {tools.length ? <p>Looked up: {tools.join(", ")}</p> : null}
      {m.sources.length ? (
        <p className="mt-1">
          Docs: {m.sources.map((s) => `${s.source} (${s.section.split(" > ").pop()})`).join("; ")}
        </p>
      ) : null}
      <p className="mt-1">
        {m.model}, {(m.input_tokens + m.output_tokens).toLocaleString("en-US")} tokens
      </p>
    </div>
  );
}

export function Chat() {
  const [status, setStatus] = useState<Status | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    fetch("/backend/api/assistant/status", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`API returned ${r.status}`))))
      .then(setStatus)
      .catch((e: Error) => setStatusError(e.message));
  }, []);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, pending]);

  async function send(text: string) {
    const content = text.trim();
    if (!content || pending) return;
    const next: Message[] = [...messages, { role: "user", content }];
    setMessages(next);
    setDraft("");
    setError(null);
    setPending(true);
    try {
      const history = next.slice(-HISTORY_LIMIT).map((m) => ({ role: m.role, content: m.content }));
      const reply = await post<Reply>("/api/assistant/chat", { messages: history });
      const { text: answer, ...rest } = reply;
      setMessages((prev) => [...prev, { role: "assistant", content: answer || "(no answer)", ...rest }]);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setMessages((prev) => prev.slice(0, -1));
      setDraft(content);
    } finally {
      setPending(false);
      inputRef.current?.focus();
    }
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void send(draft);
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void send(draft);
    }
  }

  if (statusError) {
    return (
      <Notice title="The assistant could not reach the API">
        <p>{statusError}</p>
      </Notice>
    );
  }
  if (status && !status.configured) {
    return (
      <Notice title="The assistant needs an OpenAI API key">
        <p>
          Create a key at platform.openai.com (a ChatGPT subscription does not include API access), add{" "}
          <code className="font-semibold">OPENAI_API_KEY=…</code> to <code className="font-semibold">backend/.env</code> and restart the
          API. The default model is {status.model}.
        </p>
      </Notice>
    );
  }

  return (
    <div className="max-w-3xl">
      {messages.length === 0 ? (
        <div className="mb-6">
          <p className="mb-3 text-[14px] text-ink-3">Try one of these, or ask in any language:</p>
          <ul className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
            {SUGGESTIONS.map((s) => (
              <li key={s}>
                <button
                  type="button"
                  disabled={!status}
                  onClick={() => void send(s)}
                  className="rounded-md border border-line bg-surface px-3 py-2 text-left text-[14px] text-ink-2 hover:border-line-strong hover:text-ink disabled:opacity-50"
                >
                  {s}
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <ol className="space-y-4" aria-live="polite">
        {messages.map((m, i) =>
          m.role === "user" ? (
            <li key={i} className="ml-auto w-fit max-w-[85%] rounded-md bg-ink px-4 py-2.5 text-page whitespace-pre-wrap">
              {m.content}
            </li>
          ) : (
            <li key={i} className="rounded-md border border-line bg-surface px-4 py-3 sm:px-5">
              <RichText text={m.content} />
              <Used m={m} />
            </li>
          ),
        )}
        {pending ? (
          <li className="rounded-md border border-line bg-surface px-4 py-3 text-ink-3 sm:px-5" aria-busy="true">
            <span className="animate-pulse">Looking it up in the warehouse and docs…</span>
          </li>
        ) : null}
      </ol>
      <div ref={endRef} />

      {error ? (
        <p role="alert" className="mt-4 rounded-md border border-alert px-4 py-2.5 text-[14px] text-alert">
          {error}
        </p>
      ) : null}

      <form onSubmit={onSubmit} className="sticky bottom-0 mt-6 bg-page pb-4 pt-2">
        <label htmlFor="ask" className="sr-only">
          Your question
        </label>
        <div className="flex items-end gap-2 rounded-md border border-line-strong bg-surface p-2 focus-within:border-eur">
          <textarea
            id="ask"
            ref={inputRef}
            rows={2}
            value={draft}
            maxLength={4000}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="Ask about trips, air quality, money or the data model"
            className="min-h-[2.75rem] flex-1 resize-none bg-transparent px-2 py-1.5 text-[15px] outline-none placeholder:text-ink-3"
          />
          <button
            type="submit"
            disabled={pending || !draft.trim() || !status}
            className="rounded bg-ink px-4 py-2 text-[14px] font-semibold text-page disabled:opacity-40"
          >
            Ask
          </button>
        </div>
        <div className="mt-1.5 flex justify-between text-[12px] text-ink-3">
          <span>
            Enter to send, Shift+Enter for a new line
            {status?.requests_per_hour ? `. This demo allows ${status.requests_per_hour} questions per hour.` : ""}
          </span>
          {messages.length ? (
            <button
              type="button"
              onClick={() => {
                setMessages([]);
                setError(null);
              }}
              className="underline underline-offset-2 hover:text-ink"
            >
              Clear conversation
            </button>
          ) : null}
        </div>
      </form>
    </div>
  );
}
