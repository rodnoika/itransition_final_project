import type { ReactNode } from "react";

/** Message box for empty and error states. No server-only imports, so client components can use it. */
export function Notice({ title, children, action }: { title: string; children: ReactNode; action?: ReactNode }) {
  return (
    <div className="max-w-[68ch] rounded-md border border-line-strong bg-surface p-5">
      <p className="font-bold">{title}</p>
      <div className="mt-1 text-ink-2">{children}</div>
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}
