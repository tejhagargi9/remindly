/**
 * Which kinds of nudge people actually take.
 *
 * Bar length is how often a kind was shown, so volume stays visible; the lime
 * part is how often it was added to the message. A rate on its own would make
 * one-of-two look like the equal of forty-of-eighty.
 */
import type { KindRow } from "@/lib/dashboard-api";
import { kindLabel, percent } from "@/lib/dashboard-format";
import { BAR_RADIUS, ChartCard, GAP, Legend, MARK, NUM, Tip } from "./chart-parts";

export function KindsChart({ kinds }: { kinds: KindRow[] }) {
  const widest = Math.max(...kinds.map((k) => k.shown), 1);

  return (
    <ChartCard
      title="What people take"
      hint="How often each kind of nudge was added to the message."
      legend={
        <Legend
          items={[
            { color: MARK.found, label: "Added" },
            { color: MARK.rest, label: "Shown, not added" },
          ]}
        />
      }
    >
      <ul className="space-y-3.5">
        {kinds.map((kind) => {
          const width = (kind.shown / widest) * 100;
          const addedShare = kind.shown ? (kind.added / kind.shown) * 100 : 0;
          const whole = kind.added >= kind.shown;
          return (
            <li key={kind.kind} className="group relative">
              <div className="flex items-baseline justify-between gap-4 text-xs">
                <span className="truncate font-medium text-fg">{kindLabel(kind.kind)}</span>
                {/* One number at the tip; the rest is in the tooltip and table. */}
                <span className={`shrink-0 text-subtle ${NUM}`}>
                  {kind.added} of {kind.shown}
                </span>
              </div>
              <Tip>
                {kindLabel(kind.kind)}: added {kind.added} of {kind.shown} (
                {percent(kind.acted_on)})
              </Tip>
              <div
                tabIndex={0}
                role="img"
                aria-label={`${kindLabel(kind.kind)}: shown ${kind.shown} times, added ${kind.added}`}
                className="mt-1.5 h-2.5 w-full rounded-full outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lime"
              >
                <div className="flex h-full" style={{ width: `${width}%` }}>
                  {/* The bar grows from the left, so that end stays square and
                      only the end the data reaches is rounded. */}
                  {kind.added > 0 ? (
                    <div
                      style={{
                        width: `${addedShare}%`,
                        background: MARK.found,
                        borderTopRightRadius: whole ? BAR_RADIUS : 0,
                        borderBottomRightRadius: whole ? BAR_RADIUS : 0,
                        marginRight: whole ? 0 : GAP,
                      }}
                    />
                  ) : null}
                  {!whole ? (
                    <div
                      className="flex-1"
                      style={{
                        background: MARK.rest,
                        borderTopRightRadius: BAR_RADIUS,
                        borderBottomRightRadius: BAR_RADIUS,
                      }}
                    />
                  ) : null}
                </div>
              </div>
            </li>
          );
        })}
      </ul>
    </ChartCard>
  );
}
