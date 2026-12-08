/**
 * The pieces the dashboard's two charts are made of.
 *
 * Colour does one job here: lime marks the part that is Remindly working —
 * a check that found something, a suggestion that was taken — and the brand's
 * grey carries the remainder. That is an emphasis pair, not two identities, so
 * the grey is deliberately a grey; identity comes from the legend and the
 * labels beside each mark, never from hue alone.
 */
import { cn } from "@/lib/utils";

/** Deep lime: the part that matters. Brand grey: everything else. */
export const MARK = { found: "var(--lime)", rest: "#52525b" } as const;

/** Mark specs: a 4px data-end and a 2px gap in the surface colour between fills. */
export const BAR_RADIUS = 4;
export const GAP = 2;
export const MAX_BAR = 24;

export function Legend({ items }: { items: { color: string; label: string }[] }) {
  return (
    <ul className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
      {items.map((item) => (
        <li key={item.label} className="flex items-center gap-1.5 text-xs text-subtle">
          <span
            aria-hidden
            className="size-2.5 rounded-full"
            style={{ background: item.color }}
          />
          {item.label}
        </li>
      ))}
    </ul>
  );
}

export function ChartCard({
  title,
  hint,
  legend,
  children,
  className,
}: {
  title: string;
  hint?: string;
  legend?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section className={cn("rounded-2xl border border-border bg-canvas p-5 sm:p-6", className)}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-2">
        <div>
          <h2 className="text-[0.95rem] font-semibold text-fg">{title}</h2>
          {hint ? <p className="mt-0.5 text-xs text-subtle">{hint}</p> : null}
        </div>
        {legend}
      </div>
      <div className="mt-5">{children}</div>
    </section>
  );
}

/**
 * Hover and keyboard focus show the same thing, and every value is in the
 * table view as well, so a tooltip never gates a number.
 */
export function Tip({ children }: { children: React.ReactNode }) {
  return (
    <span
      role="tooltip"
      className="pointer-events-none absolute bottom-full left-1/2 z-10 mb-2 hidden -translate-x-1/2 whitespace-nowrap rounded-lg bg-fg px-2.5 py-1.5 text-xs text-canvas shadow-sm group-hover:block group-focus-visible:block"
    >
      {children}
    </span>
  );
}

/** Values line up in columns here, so these digits should too. */
export const NUM = "tabular-nums";
