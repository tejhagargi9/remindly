"use client";

/**
 * Picking which workspace to look at.
 *
 * Only shown when there's a choice: a Slack sign-in sees exactly one, and a
 * control with a single option is just furniture. Discord sign-ins see every
 * server they share with Remindly.
 */
import { Check, ChevronDown } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { Workspace } from "@/lib/dashboard-api";

export function WorkspaceSwitcher({
  workspaces,
  current,
  onPick,
}: {
  workspaces: Workspace[];
  current: string;
  onPick: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    const escape = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  if (workspaces.length < 2) return null;
  const here = workspaces.find((w) => w.id === current);

  return (
    <div ref={box} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="listbox"
        aria-expanded={open}
        className="flex items-center gap-1.5 rounded-lg border border-border bg-canvas px-2.5 py-1.5 text-sm text-fg hover:bg-raised"
      >
        <span className="max-w-[12rem] truncate">
          {here?.name ?? "Workspace"}
        </span>
        <ChevronDown aria-hidden className="size-3.5 text-subtle" />
      </button>

      {open ? (
        <ul
          role="listbox"
          aria-label="Workspace"
          className="absolute right-0 z-30 mt-1.5 max-h-72 w-60 overflow-auto rounded-xl border border-border bg-canvas p-1 shadow-lg"
        >
          {workspaces.map((w) => (
            <li key={w.id}>
              <button
                type="button"
                role="option"
                aria-selected={w.id === current}
                onClick={() => {
                  setOpen(false);
                  if (w.id !== current) onPick(w.id);
                }}
                className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-sm text-fg hover:bg-raised"
              >
                <Check
                  aria-hidden
                  className={`size-3.5 shrink-0 ${w.id === current ? "text-lime-text" : "invisible"}`}
                />
                <span className="truncate">{w.name}</span>
                <span className="ml-auto shrink-0 text-xs capitalize text-subtle">
                  {w.platform}
                </span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
