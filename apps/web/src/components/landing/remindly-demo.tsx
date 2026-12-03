"use client";

import { useEffect, useRef, useState } from "react";
import { Check, CornerDownLeft, EyeOff, Hash, RotateCcw, TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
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

type Phase = "draft" | "checking" | "results" | "sent";

export function RemindlyDemo() {
  const [phase, setPhase] = useState<Phase>("draft");
  const [added, setAdded] = useState<string[]>([]);
  const rootRef = useRef<HTMLDivElement>(null);
  const autoRan = useRef(false);

  const message = DRAFT + NUDGES.filter((n) => added.includes(n.id)).map((n) => n.addText).join("");

  function runCheck() {
    setAdded([]);
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduce) {
      setPhase("results");
      return;
    }
    setPhase("checking");
    window.setTimeout(() => setPhase("results"), 900);
  }

  // Run the check once, the first time the demo scrolls into view.
  useEffect(() => {
    const el = rootRef.current;
    if (!el) return;
    const io = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting && !autoRan.current) {
          autoRan.current = true;
          window.setTimeout(runCheck, 700);
          io.disconnect();
        }
      },
      { threshold: 0.5 },
    );
    io.observe(el);
    return () => io.disconnect();
  }, []);

  function toggle(id: string) {
    setAdded((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }

  function reset() {
    setAdded([]);
    setPhase("draft");
  }

  return (
    <div
      ref={rootRef}
      className="overflow-hidden rounded-[1.25rem] border border-white/70 bg-white/80 shadow-[0_30px_80px_-30px_rgba(40,44,120,0.35)] backdrop-blur-xl"
    >
      {/* Channel bar */}
      <div className="flex items-center justify-between border-b border-border/70 px-5 py-3">
        <div className="flex items-center gap-1.5 text-[0.95rem] font-medium text-ink">
          <Hash className="size-4 text-slate" aria-hidden />
          payments
        </div>
        <span className="text-xs text-slate">Your team chat</span>
      </div>

      <div className="space-y-5 px-5 pt-5 pb-5 sm:px-6">
        {/* Earlier conversation, faded */}
        <ul className="space-y-3 text-sm" aria-label="Earlier messages">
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

        {phase !== "sent" ? (
          <>
            {/* Composer */}
            <div className="rounded-xl border border-border bg-frost/70 px-4 py-3">
              <p className="text-sm leading-relaxed text-ink">
                <span className="mr-1.5 rounded-md bg-lilac/70 px-1.5 py-0.5 text-[0.8rem] font-medium text-iris">
                  /remindly
                </span>
                {message}
              </p>
            </div>

            {/* Private reply */}
            <div aria-live="polite">
              {phase === "draft" && (
                <div className="flex justify-end">
                  <Button
                    onClick={runCheck}
                    className="h-9 rounded-full bg-ink px-4 hover:bg-iris"
                  >
                    <CornerDownLeft data-icon="inline-start" />
                    Run /remindly
                  </Button>
                </div>
              )}

              {phase === "checking" && (
                <p className="flex items-center gap-2 text-sm text-slate">
                  <span className="relative flex size-2">
                    <span className="absolute inline-flex size-full animate-ping rounded-full bg-iris/60" />
                    <span className="relative inline-flex size-2 rounded-full bg-iris" />
                  </span>
                  Checking what your team said…
                </p>
              )}

              {phase === "results" && (
                <div className="space-y-3">
                  <p className="flex items-center gap-1.5 text-xs text-slate">
                    <EyeOff className="size-3.5" aria-hidden />
                    Only you can see this
                  </p>
                  <ul className="space-y-2.5">
                    {NUDGES.map((n, i) => {
                      const isAdded = added.includes(n.id);
                      return (
                        <li
                          key={n.id}
                          className="nudge-in rounded-xl border border-border bg-white px-4 py-3"
                          style={{ animationDelay: `${i * 140}ms` }}
                        >
                          <div className="flex items-start gap-3">
                            <TriangleAlert
                              className="mt-0.5 size-4 shrink-0 text-amber-note"
                              aria-hidden
                            />
                            <div className="min-w-0 flex-1 space-y-1.5">
                              <p className="text-sm font-medium text-ink">{n.text}</p>
                              <blockquote className="border-l-2 border-lilac pl-3 text-[0.8rem] leading-relaxed text-slate">
                                “{n.source.quote}”
                                <footer className="mt-0.5 text-[0.75rem] text-slate/80">
                                  {n.source.author} in #{n.source.channel}, {n.source.when}
                                </footer>
                              </blockquote>
                            </div>
                            <Button
                              variant={isAdded ? "secondary" : "outline"}
                              size="sm"
                              aria-pressed={isAdded}
                              onClick={() => toggle(n.id)}
                              className={cn(
                                "shrink-0 rounded-full px-3",
                                isAdded && "border-iris/30 bg-lilac/50 text-iris",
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
                            </Button>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                  <div className="flex justify-end gap-2 pt-1">
                    <Button variant="ghost" size="sm" className="rounded-full px-3" onClick={reset}>
                      Cancel
                    </Button>
                    <Button
                      size="sm"
                      className="rounded-full bg-ink px-4 hover:bg-iris"
                      onClick={() => setPhase("sent")}
                    >
                      Send
                    </Button>
                  </div>
                </div>
              )}
            </div>
          </>
        ) : (
          <div className="flex items-center justify-between gap-3 rounded-xl bg-frost/70 px-4 py-3 text-sm text-slate">
            <span>
              {added.length === 0
                ? "Sent as it was. Remindly never changes a message without your click."
                : `Sent with ${added.length} ${added.length === 1 ? "addition" : "additions"} you chose.`}
            </span>
            <Button variant="outline" size="sm" className="shrink-0 rounded-full px-3" onClick={reset}>
              <RotateCcw data-icon="inline-start" />
              Try again
            </Button>
          </div>
        )}
      </div>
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
    <li className={cn(faded && "opacity-60")}>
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
      <span
        aria-hidden
        className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-glacier to-lilac text-[0.7rem] font-semibold text-ink/80"
      >
        {author[0]}
      </span>
      <div className="min-w-0">
        <p className="text-[0.8rem]">
          <span className="font-semibold text-ink">{author}</span>
          <span className="ml-2 text-slate">{time}</span>
        </p>
        <p className="leading-relaxed text-ink">{children}</p>
      </div>
    </div>
  );
}
