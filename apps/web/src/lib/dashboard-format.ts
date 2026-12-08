/** Formatting the dashboard shares between its tiles, charts and tables. */

/** Nudge kinds as the engine names them (remindly_core.models.NudgeKind). */
const KIND_LABELS: Record<string, string> = {
  conflict: "Conflicts",
  missing_context: "Missing context",
  open_question: "Open questions",
  promise: "Promises",
  checklist: "Checklist",
};

export const kindLabel = (kind: string) =>
  KIND_LABELS[kind] ?? kind.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

export const percent = (fraction: number) => `${Math.round(fraction * 100)}%`;

export function duration(ms: number) {
  if (!ms) return "—";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

/**
 * The API buckets by UTC day and sends midnight UTC. Rendering that in the
 * reader's zone would move a day's work to the day before for anyone west of
 * UTC, so the label is read back in UTC too — the bucket's own day.
 */
export function dayLabel(iso: string, opts: Intl.DateTimeFormatOptions = {}) {
  return new Date(iso).toLocaleDateString(undefined, {
    timeZone: "UTC",
    day: "numeric",
    month: "short",
    ...opts,
  });
}

export const RANGES = [
  { days: 7, label: "7 days" },
  { days: 30, label: "30 days" },
  { days: 90, label: "90 days" },
] as const;
