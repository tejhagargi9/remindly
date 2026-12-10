/**
 * Checks per day: how much the team used Remindly, and how often it found
 * something. The two stack because "nudged" is part of "checks", so the column
 * height is the day's total and the lime part is the half that earned its keep.
 */
import type { DayRow } from "@/lib/dashboard-api";
import { dayLabel } from "@/lib/dashboard-format";
import { BAR_RADIUS, ChartCard, GAP, Legend, MARK, MAX_BAR, NUM, Tip } from "./chart-parts";

/** Clean round ticks, and never a flat axis when every day is zero. */
function ticks(max: number) {
  const top = Math.max(max, 1);
  const step = Math.max(1, Math.ceil(top / 3));
  const ceiling = step * 3;
  return { ceiling, values: [ceiling, step * 2, step, 0] };
}

const PLOT_HEIGHT = 168;

export function DailyChart({ days }: { days: DayRow[] }) {
  const busiest = Math.max(...days.map((d) => d.checks), 0);
  const { ceiling, values } = ticks(busiest);
  // Label the busiest day only: a number on every column is chaos and goes
  // unread. The rest are in the tooltip and the table.
  const peak = days.findIndex((d) => d.checks === busiest && busiest > 0);

  return (
    <ChartCard
      title="Checks per day"
      hint={`Tallest day: ${busiest} ${busiest === 1 ? "check" : "checks"}.`}
      legend={
        <Legend
          items={[
            { color: MARK.found, label: "Found something" },
            { color: MARK.rest, label: "Nothing missing" },
          ]}
        />
      }
    >
      <div className="flex gap-3">
        {/* Ticks carry the values the columns aren't labelled with. */}
        <div
          aria-hidden
          className={`flex w-7 shrink-0 flex-col justify-between text-right text-[0.7rem] text-subtle ${NUM}`}
          style={{ height: PLOT_HEIGHT }}
        >
          {values.map((v) => (
            <span key={v} className="leading-none">
              {v}
            </span>
          ))}
        </div>

        <div className="min-w-0 flex-1">
          <div className="relative" style={{ height: PLOT_HEIGHT }}>
            {/* Hairline, solid, one step off the surface. */}
            <div aria-hidden className="absolute inset-0 flex flex-col justify-between">
              {values.map((v) => (
                <div key={v} className="h-px w-full bg-border" />
              ))}
            </div>

            <ol className="absolute inset-0 flex items-end justify-between gap-[2px]">
              {days.map((day, i) => {
                const clean = day.checks - day.nudged;
                const height = (day.checks / ceiling) * PLOT_HEIGHT;
                const foundHeight = (day.nudged / ceiling) * PLOT_HEIGHT;
                const label = dayLabel(day.day);
                return (
                  <li
                    key={day.day}
                    className="group relative flex min-w-0 flex-1 flex-col justify-end"
                    style={{ maxWidth: MAX_BAR }}
                  >
                    <Tip>
                      {label}: {day.checks} {day.checks === 1 ? "check" : "checks"}
                      {day.nudged > 0 ? `, ${day.nudged} found something` : ""}
                    </Tip>
                    {i === peak ? (
                      <span
                        className={`absolute -top-5 left-1/2 -translate-x-1/2 text-[0.7rem] font-medium text-fg ${NUM}`}
                      >
                        {day.checks}
                      </span>
                    ) : null}
                    <div
                      tabIndex={0}
                      role="img"
                      aria-label={`${label}: ${day.checks} checks, ${day.nudged} found something`}
                      className="flex w-full flex-col justify-end rounded-t-[4px] outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lime"
                      style={{ height: Math.max(height, day.checks > 0 ? 3 : 0) }}
                    >
                      {day.nudged > 0 ? (
                        <div
                          style={{
                            height: Math.max(foundHeight, 3),
                            background: MARK.found,
                            borderTopLeftRadius: BAR_RADIUS,
                            borderTopRightRadius: BAR_RADIUS,
                            // The surface doing the separating, not a border.
                            marginBottom: clean > 0 ? GAP : 0,
                          }}
                        />
                      ) : null}
                      {clean > 0 ? (
                        <div
                          className="flex-1"
                          style={{
                            background: MARK.rest,
                            // Square at the baseline; rounded only where the
                            // column actually ends.
                            borderTopLeftRadius: day.nudged > 0 ? 0 : BAR_RADIUS,
                            borderTopRightRadius: day.nudged > 0 ? 0 : BAR_RADIUS,
                          }}
                        />
                      ) : null}
                    </div>
                  </li>
                );
              })}
            </ol>
          </div>

          {/* Sized to include the axis band, so the card never scrolls. */}
          <ol
            aria-hidden
            className="mt-2 flex justify-between gap-[2px] text-[0.7rem] text-subtle"
          >
            {days.map((day, i) => (
              <li
                key={day.day}
                className="min-w-0 flex-1 truncate text-center"
                style={{ maxWidth: MAX_BAR }}
              >
                {/* Every label would collide; show the ends and the peak. */}
                {i === 0 || i === days.length - 1 || i === peak ? dayLabel(day.day) : ""}
              </li>
            ))}
          </ol>
        </div>
      </div>
    </ChartCard>
  );
}
