"use client";

import { useEffect, useRef, useState } from "react";
import { Check, CornerDownLeft, EyeOff, Hash, TriangleAlert } from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

type Nudge = {
  id: string;
  text: string;
  addText: string;
  source: { author: string; channel: string; when: string; quote: string };
};

const DRAFT = "PR #412 is up for review, retry logic for payments.";

const NUDGES: Nudge[] = [
  {
    id: "migration",
    text: "PR #412 needs the orders DB migration before deploy.",
    addText: " Needs the orders DB migration (0087) before deploy.",
    source: {
      author: "Ravi",
      channel: "db-changes",
      when: "14 Oct",
      quote: "Anything touching payment retries needs migration 0087 on orders first.",
    },
  },
  {
    id: "eta",
    text: "Amit asked yesterday when this goes live. Add an ETA?",
    addText: " ETA: Thursday, after the migration.",
    source: {
      author: "Amit",
      channel: "payments",
      when: "Yesterday",
      quote: "Any ETA on the retry fix? Support keeps asking.",
    },
  },
];

const ALL_IDS = NUDGES.map((n) => n.id);

type Phase = "typing" | "ready" | "checking" | "results" | "sent";
type Target = "run" | "migration" | "eta" | "send";

type DemoState = {
  phase: Phase;
  typed: string;
  added: string[];
  pressed: Target | null;
};

const INITIAL: DemoState = { phase: "typing", typed: "", added: [], pressed: null };
// Shown as a still frame when the visitor prefers reduced motion.
const STILL: DemoState = { phase: "results", typed: DRAFT, added: ALL_IDS, pressed: null };

/**
 * Self-playing /remindly demo. A scripted cursor types the draft, runs the
 * check, adds both nudges and sends. It is display-only: nothing here is
 * clickable or focusable.
 */
export function RemindlyDemo() {
  const [state, setState] = useState<DemoState>(STILL);
  const [cursor, setCursor] = useState({ x: 0, y: 0, visible: false, down: false });
  const [reducedMotion, setReducedMotion] = useState(false);

  const stageRef = useRef<HTMLDivElement>(null);
  const cardRef = useRef<HTMLDivElement>(null);
  const targets = useRef<Partial<Record<Target, HTMLElement | null>>>({});
  const visibleRef = useRef(false);

  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;

    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduce) {
      setReducedMotion(true);
      return;
    }

    let cancelled = false;

    // Until it starts, the card shows the finished frame. It starts once the
    // visitor has scrolled and the whole card is on screen; after that it keeps
    // playing while any of it is visible.
    const card = cardRef.current ?? stage;
    let started = false;
    let onScreen = false;

    const tryStart = () => {
      if (started || window.scrollY <= 0) return;
      const r = card.getBoundingClientRect();
      const vh = window.innerHeight;
      const whollyVisible = r.height <= vh ? r.top >= 0 && r.bottom <= vh : r.top <= vh * 0.1; // taller than the screen
      if (whollyVisible) {
        started = true;
        window.removeEventListener("scroll", tryStart);
        window.removeEventListener("resize", tryStart);
      }
      visibleRef.current = started && onScreen && !document.hidden;
    };
    window.addEventListener("scroll", tryStart, { passive: true });
    window.addEventListener("resize", tryStart);

    const io = new IntersectionObserver(([entry]) => {
      onScreen = entry.isIntersecting;
      visibleRef.current = started && onScreen && !document.hidden;
      tryStart();
    });
    io.observe(card);
    const onVisibility = () => {
      visibleRef.current = started && onScreen && !document.hidden;
    };
    document.addEventListener("visibilitychange", onVisibility);

    // Waits `ms`, then holds while the demo is off-screen or the tab is hidden.
    const sleep = async (ms: number) => {
      await new Promise((r) => setTimeout(r, ms));
      while (!cancelled && (!visibleRef.current || document.hidden)) {
        await new Promise((r) => setTimeout(r, 250));
      }
      if (cancelled) throw new Error("cancelled");
    };

    const restPoint = () => {
      const s = stage.getBoundingClientRect();
      return { x: s.width * 0.78, y: s.height * 0.92 };
    };

    const moveTo = async (t: Target) => {
      const el = targets.current[t];
      if (!el) return;
      const s = stage.getBoundingClientRect();
      const r = el.getBoundingClientRect();
      setCursor((c) => ({
        ...c,
        visible: true,
        x: r.left - s.left + r.width * 0.58,
        y: r.top - s.top + r.height * 0.62,
      }));
      await sleep(820);
    };

    const click = async (t: Target, after: () => void) => {
      setCursor((c) => ({ ...c, down: true }));
      setState((st) => ({ ...st, pressed: t }));
      await sleep(140);
      setCursor((c) => ({ ...c, down: false }));
      setState((st) => ({ ...st, pressed: null }));
      after();
    };

    const loop = async () => {
      // Wait until the demo is first on screen.
      await sleep(400);
      for (;;) {
        setState(INITIAL);
        setCursor({ ...restPoint(), visible: false, down: false });
        await sleep(500);

        for (let i = 1; i <= DRAFT.length; i++) {
          setState((st) => ({ ...st, typed: DRAFT.slice(0, i) }));
          await sleep(DRAFT[i - 1] === " " ? 55 : 32);
        }
        setState((st) => ({ ...st, phase: "ready" }));
        setCursor((c) => ({ ...c, visible: true }));
        await sleep(450);

        await moveTo("run");
        await click("run", () => setState((st) => ({ ...st, phase: "checking" })));
        await sleep(1100);
        setState((st) => ({ ...st, phase: "results" }));
        await sleep(1500);

        for (const id of ALL_IDS) {
          await moveTo(id as Target);
          await click(id as Target, () => setState((st) => ({ ...st, added: [...st.added, id] })));
          await sleep(750);
        }

        await moveTo("send");
        await click("send", () => setState((st) => ({ ...st, phase: "sent" })));
        await sleep(300);
        setCursor((c) => ({ ...c, ...restPoint() }));
        await sleep(3200);
        setCursor((c) => ({ ...c, visible: false }));
        await sleep(600);
      }
    };

    loop().catch(() => {
      /* cancelled on unmount */
    });

    return () => {
      cancelled = true;
      io.disconnect();
      window.removeEventListener("scroll", tryStart);
      window.removeEventListener("resize", tryStart);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  const setTarget = (t: Target) => (el: HTMLElement | null) => {
    targets.current[t] = el;
  };

  return (
    <figure className="m-0">
      <figcaption className="sr-only">
        Demo: someone types &ldquo;{DRAFT}&rdquo; and runs /remindly. Remindly privately points out
        that the PR needs the orders DB migration before deploy, and that Amit asked for an ETA,
        each with the message it came from. They add both and send.
      </figcaption>
      <div
        ref={cardRef}
        aria-hidden
        className="pointer-events-none overflow-hidden rounded-[1.25rem] border border-border bg-canvas shadow-[0_30px_80px_-30px_rgba(11,11,11,0.18)] select-none"
      >
        {/* Channel bar */}
        <div className="flex items-center justify-between border-b border-border/70 px-5 py-3">
          <div className="flex items-center gap-1.5 text-[0.95rem] font-medium text-fg">
            <Hash className="size-4 text-subtle" />
            payments
          </div>
          <span className="text-xs text-subtle">Your team chat</span>
        </div>

        <div ref={stageRef} className="relative grid px-5 pt-5 pb-5 sm:px-6">
          {/* Invisible copy of the tallest state, so the card never changes height. */}
          <div className="invisible col-start-1 row-start-1">
            <DemoBody state={STILL} />
          </div>
          <div className="col-start-1 row-start-1 self-end">
            <DemoBody state={state} setTarget={setTarget} />
          </div>

          {!reducedMotion && <MacCursor {...cursor} />}
        </div>
      </div>
    </figure>
  );
}

function DemoBody({
  state,
  setTarget,
}: {
  state: DemoState;
  setTarget?: (t: Target) => (el: HTMLElement | null) => void;
}) {
  const { phase, typed, added, pressed } = state;
  const message =
    typed +
    NUDGES.filter((n) => added.includes(n.id))
      .map((n) => n.addText)
      .join("");
  const ref = (t: Target) => (setTarget ? setTarget(t) : undefined);
  const press = (t: Target) => pressed === t && "scale-[0.96] brightness-95";

  return (
    <div className="space-y-5">
      <ul className="space-y-3 text-sm">
        <ChatLine author="Amit" time="Yesterday 18:02" faded>
          Any ETA on the retry fix? Support keeps asking.
        </ChatLine>
        <ChatLine author="Priya" time="Yesterday 18:10" faded>
          Tej is on it, I think.
        </ChatLine>
        {phase === "sent" && (
          <li className="nudge-in">
            <ChatBody author="You" time="Just now">
              {message}
            </ChatBody>
          </li>
        )}
      </ul>

      {phase === "sent" ? (
        <p className="nudge-in flex items-center gap-2 rounded-xl bg-raised px-4 py-3 text-sm text-subtle">
          <Check className="size-4 text-lime" />
          Sent with the {added.length === 1 ? "addition" : `${added.length} additions`} you chose.
        </p>
      ) : (
        <>
          {/* Composer */}
          <div className="rounded-xl border border-border bg-raised px-4 py-3">
            <p className="min-h-[1.625em] text-sm leading-relaxed text-fg">
              <span className="mr-1.5 rounded-md bg-lime/15 px-1.5 py-0.5 text-[0.8rem] font-medium text-lime-text">
                /remindly
              </span>
              {message}
              {phase === "typing" && (
                <span className="ml-px inline-block h-[1.05em] w-px translate-y-[0.15em] animate-pulse bg-lime" />
              )}
            </p>
          </div>

          {(phase === "typing" || phase === "ready") && (
            <div className="flex justify-end">
              <span
                ref={ref("run")}
                className={cn(
                  buttonVariants(),
                  "h-9 rounded-full bg-primary text-primary-foreground px-4 transition-transform",
                  phase === "typing" && "opacity-40",
                  press("run"),
                )}
              >
                <CornerDownLeft data-icon="inline-start" />
                Run /remindly
              </span>
            </div>
          )}

          {phase === "checking" && (
            <p className="flex items-center gap-2 text-sm text-subtle">
              <span className="relative flex size-2">
                <span className="absolute inline-flex size-full animate-ping rounded-full bg-lime/60" />
                <span className="relative inline-flex size-2 rounded-full bg-lime" />
              </span>
              Checking what your team said…
            </p>
          )}

          {phase === "results" && (
            <div className="space-y-3">
              <p className="flex items-center gap-1.5 text-xs text-subtle">
                <EyeOff className="size-3.5" />
                Only you can see this
              </p>
              <ul className="space-y-2.5">
                {NUDGES.map((n, i) => {
                  const isAdded = added.includes(n.id);
                  return (
                    <li
                      key={n.id}
                      className="nudge-in rounded-xl border border-border bg-surface px-4 py-3"
                      style={{ animationDelay: `${i * 140}ms` }}
                    >
                      <div className="flex items-start gap-3">
                        <TriangleAlert className="mt-0.5 size-4 shrink-0 text-lime" />
                        <div className="min-w-0 flex-1 space-y-1.5">
                          <p className="text-sm font-medium text-fg">{n.text}</p>
                          <blockquote className="border-l-2 border-lime/40 pl-3 text-[0.8rem] leading-relaxed text-subtle">
                            “{n.source.quote}”
                            <span className="mt-0.5 block text-[0.75rem] text-subtle">
                              {n.source.author} in #{n.source.channel}, {n.source.when}
                            </span>
                          </blockquote>
                        </div>
                        <span
                          ref={ref(n.id as Target)}
                          className={cn(
                            buttonVariants({
                              variant: isAdded ? "secondary" : "outline",
                              size: "sm",
                            }),
                            "shrink-0 rounded-full px-3 transition-transform",
                            isAdded && "border-lime/30 bg-lime/15 text-lime-text",
                            press(n.id as Target),
                          )}
                        >
                          {isAdded ? (
                            <>
                              <Check data-icon="inline-start" />
                              Added
                            </>
                          ) : (
                            "Add"
                          )}
                        </span>
                      </div>
                    </li>
                  );
                })}
              </ul>
              <div className="flex justify-end gap-2 pt-1">
                <span
                  className={cn(
                    buttonVariants({ variant: "ghost", size: "sm" }),
                    "rounded-full px-3",
                  )}
                >
                  Cancel
                </span>
                <span
                  ref={ref("send")}
                  className={cn(
                    buttonVariants({ size: "sm" }),
                    "rounded-full bg-primary text-primary-foreground px-4 transition-transform",
                    press("send"),
                  )}
                >
                  Send
                </span>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}

/** macOS-style arrow pointer that glides between targets. */
function MacCursor({
  x,
  y,
  visible,
  down,
}: {
  x: number;
  y: number;
  visible: boolean;
  down: boolean;
}) {
  return (
    <div
      className="absolute top-0 left-0 z-10 transition-[transform,opacity] duration-[780ms] ease-[cubic-bezier(0.45,0.05,0.2,1)]"
      style={{ transform: `translate3d(${x}px, ${y}px, 0)`, opacity: visible ? 1 : 0 }}
    >
      <svg
        width="22"
        height="30"
        viewBox="0 0 22 30"
        className="-translate-x-[3px] -translate-y-[2px] drop-shadow-[0_2px_3px_rgba(0,0,0,0.3)] transition-transform duration-100"
        style={{ transform: down ? "scale(0.86)" : "scale(1)", transformOrigin: "3px 2px" }}
      >
        <path
          d="M3 2 L3 24.5 L8.6 19.3 L12.3 27.8 L16 26.2 L12.4 17.9 L20 17.9 Z"
          fill="#000"
          stroke="#fff"
          strokeWidth="1.7"
          strokeLinejoin="round"
        />
      </svg>
    </div>
  );
}

function ChatLine({
  author,
  time,
  faded,
  children,
}: {
  author: string;
  time: string;
  faded?: boolean;
  children: React.ReactNode;
}) {
  return (
    <li className={cn(faded && "[&_p:last-child]:text-fg/65")}>
      <ChatBody author={author} time={time}>
        {children}
      </ChatBody>
    </li>
  );
}

function ChatBody({
  author,
  time,
  children,
}: {
  author: string;
  time: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex gap-3">
      <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-raised text-[0.7rem] font-semibold text-fg/80">
        {author[0]}
      </span>
      <div className="min-w-0">
        <p className="text-[0.8rem]">
          <span className="font-semibold text-fg">{author}</span>
          <span className="ml-2 text-subtle">{time}</span>
        </p>
        <p className="leading-relaxed text-fg">{children}</p>
      </div>
    </div>
  );
}
