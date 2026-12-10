/**
 * A headline number. One bar would be a worse version of this, so the numbers
 * that have no shape over time stay numbers.
 */
import { cn } from "@/lib/utils";

export function StatTile({
  label,
  value,
  hint,
  className,
}: {
  label: string;
  value: string;
  hint?: string;
  className?: string;
}) {
  return (
    <div className={cn("rounded-2xl border border-border bg-canvas p-5", className)}>
      <p className="text-xs font-medium text-subtle">{label}</p>
      {/* Proportional figures: tabular digits read loose at this size. */}
      <p className="mt-2 text-[2rem] leading-none font-semibold tracking-tight text-fg">
        {value}
      </p>
      {hint ? <p className="mt-2 text-xs leading-relaxed text-subtle">{hint}</p> : null}
    </div>
  );
}
