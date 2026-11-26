"use client";

import { useLinkStatus } from "next/link";

/**
 * Feedback for a clicked link while the next page loads: a small spinner in the link and a thin
 * bar across the top of the window. Both appear only after 150 ms, so fast navigations stay quiet.
 * Must be rendered inside a <Link>.
 */
export function PendingHint() {
  const { pending } = useLinkStatus();
  return (
    <>
      <span aria-hidden className={`pending-spinner ${pending ? "is-pending" : ""}`} />
      {pending ? (
        <span role="status" className="pending-bar">
          <span className="sr-only">Loading</span>
        </span>
      ) : null}
    </>
  );
}
