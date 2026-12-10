"use client";

/**
 * Every number the charts show, as text. A tooltip enhances; it never gates a
 * value, and a screen reader or a print-out should not be a second-class way
 * to read this page.
 */
import { ChevronDown } from "lucide-react";
import { useState } from "react";
import type { Overview } from "@/lib/dashboard-api";
import { dayLabel, kindLabel, percent } from "@/lib/dashboard-format";
import { NUM } from "./chart-parts";

export function TableView({ data }: { data: Overview }) {
  const [open, setOpen] = useState(false);

  return (
    <section className="rounded-2xl border border-border bg-canvas">
      <h2>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          className="flex w-full items-center justify-between gap-4 rounded-2xl px-5 py-4 text-left text-[0.95rem] font-semibold text-fg transition-colors hover:bg-surface"
        >
          All the numbers
          <ChevronDown
            aria-hidden
            className={`size-4 shrink-0 text-subtle transition-transform ${open ? "rotate-180" : ""}`}
          />
        </button>
      </h2>

      {open ? (
        <div className="space-y-8 border-t border-border px-5 py-5">
          <Table
            caption="Checks per day"
            head={["Day", "Checks", "Found something"]}
            rows={data.daily.map((d) => [
              dayLabel(d.day, { year: "numeric" }),
              String(d.checks),
              String(d.nudged),
            ])}
          />
          <Table
            caption="Nudges by kind"
            head={["Kind", "Shown", "Added", "Added share"]}
            rows={data.kinds.map((k) => [
              kindLabel(k.kind),
              String(k.shown),
              String(k.added),
              percent(k.acted_on),
            ])}
          />
        </div>
      ) : null}
    </section>
  );
}

function Table({
  caption,
  head,
  rows,
}: {
  caption: string;
  head: string[];
  rows: string[][];
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <caption className="mb-2 text-left text-xs font-medium text-subtle">{caption}</caption>
        <thead>
          <tr className="border-b border-border">
            {head.map((h, i) => (
              <th
                key={h}
                scope="col"
                className={`py-2 pr-4 text-xs font-medium text-subtle ${i === 0 ? "text-left" : "text-right"}`}
              >
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td colSpan={head.length} className="py-3 text-sm text-subtle">
                Nothing yet.
              </td>
            </tr>
          ) : (
            rows.map((row) => (
              <tr key={row[0]} className="border-b border-border/60 last:border-0">
                {row.map((cell, i) => (
                  <td
                    key={`${row[0]}-${head[i]}`}
                    className={`py-2 pr-4 ${i === 0 ? "text-left text-fg" : `text-right text-subtle ${NUM}`}`}
                  >
                    {cell}
                  </td>
                ))}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}
