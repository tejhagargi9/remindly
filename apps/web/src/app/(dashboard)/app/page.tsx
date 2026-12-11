"use client";

/**
 * The dashboard.
 *
 * Client-rendered on purpose: the session cookie belongs to the API's domain,
 * so a server render has no way to ask who is looking. Nothing here is public,
 * so there is nothing to gain from rendering it ahead of time either.
 */
import { LogOut, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { DailyChart } from "@/components/dashboard/daily-chart";
import { DangerZone } from "@/components/dashboard/danger-zone";
import { KindsChart } from "@/components/dashboard/kinds-chart";
import { SignIn } from "@/components/dashboard/sign-in";
import { StatTile } from "@/components/dashboard/stat-tile";
import { TableView } from "@/components/dashboard/table-view";
import { WorkspaceSwitcher } from "@/components/dashboard/workspace-switcher";
import { Wordmark } from "@/components/site/wordmark";
import { Button } from "@/components/ui/button";
import {
  ApiError,
  getMe,
  getOverview,
  type Me,
  type Overview,
  signOut,
  SignedOut,
} from "@/lib/dashboard-api";
import { duration, percent, RANGES } from "@/lib/dashboard-format";
import {
  clearSignedIn,
  clearReinstall,
  markSignedIn,
} from "@/lib/dashboard-marker";

type State =
  | { status: "loading" }
  | { status: "signed-out"; reason?: string; cookieBlocked?: boolean }
  | { status: "error"; message: string }
  | { status: "ready"; me: Me; data: Overview };

export default function DashboardPage() {
  const [days, setDays] = useState<number>(30);
  // Undefined means "whichever I signed in to"; the API decides.
  const [workspace, setWorkspace] = useState<string | undefined>(undefined);
  const [state, setState] = useState<State>({ status: "loading" });

  const signIn = useRef<{ justSignedIn: boolean; error?: string } | null>(null);

  const load = useCallback(async (period: number, where?: string) => {
    // ?signed_in and ?error describe the sign-in that just happened. Read them
    // once, then drop them from the address: left there, a reload or a trip
    // back through history after signing out reports a sign-in that's over.
    // Kept in a ref because load runs again on every period or workspace change.
    if (signIn.current === null) {
      const params = new URLSearchParams(window.location.search);
      signIn.current = {
        justSignedIn: params.get("signed_in") === "1",
        error: params.get("error") ?? undefined,
      };
      if (params.has("signed_in") || params.has("error")) {
        params.delete("signed_in");
        params.delete("error");
        const query = params.toString();
        window.history.replaceState(
          null,
          "",
          window.location.pathname + (query ? `?${query}` : "") + window.location.hash,
        );
      }
    }
    const { justSignedIn, error } = signIn.current;
    try {
      // Together: one round trip's worth of waiting instead of two.
      const [me, data] = await Promise.all([
        getMe(where),
        getOverview(period, where),
      ]);
      // Lets the website send you here instead of showing the landing page.
      markSignedIn();
      // Signed in there, so it's installed: no reinstall left to offer.
      if (me.platforms.includes("slack")) clearReinstall("slack");
      if (me.platforms.includes("discord")) clearReinstall("discord");
      setState({ status: "ready", me, data });
    } catch (e) {
      if (e instanceof SignedOut) {
        // The session is gone, so the website should stop redirecting here.
        clearSignedIn();
        // The API says a session was created, yet it won't authenticate us:
        // the cookie was set and the browser declined to send it back.
        setState({
          status: "signed-out",
          reason: error,
          cookieBlocked: justSignedIn,
        });
      } else {
        setState({
          status: "error",
          message: e instanceof ApiError ? e.message : "Something went wrong.",
        });
      }
    }
  }, []);

  useEffect(() => {
    void load(days, workspace);
  }, [days, workspace, load]);

  if (state.status === "signed-out")
    return <SignIn reason={state.reason} cookieBlocked={state.cookieBlocked} />;

  return (
    <>
      <header className="border-b border-border bg-canvas">
        <div className="mx-auto flex h-16 max-w-5xl items-center justify-between gap-4 px-5 sm:px-8">
          <Wordmark />
          {state.status === "ready" ? (
            <div className="flex items-center gap-3">
              <WorkspaceSwitcher
                workspaces={state.me.workspaces}
                current={state.me.workspace_id}
                platforms={state.me.platforms}
                onPick={setWorkspace}
              />
              <span className="hidden text-sm text-subtle sm:inline">
                {state.me.name}
                {state.me.workspaces.length < 2
                  ? ` · ${state.me.workspace}`
                  : ""}
              </span>
              <Button
                variant="ghost"
                size="sm"
                onClick={async () => {
                  await signOut().catch(() => undefined);
                  clearSignedIn();
                  setState({ status: "signed-out" });
                }}
              >
                <LogOut aria-hidden />
                Sign out
              </Button>
            </div>
          ) : null}
        </div>
      </header>

      <main id="main" className="mx-auto max-w-5xl px-5 py-8 sm:px-8 sm:py-10">
        {state.status === "loading" ? <Loading /> : null}

        {state.status === "error" ? (
          <div className="rounded-2xl border border-border bg-canvas p-6">
            <h1 className="text-[0.95rem] font-semibold text-fg">
              {state.message}
            </h1>
            <Button
              variant="outline"
              className="mt-4"
              onClick={() => void load(days)}
            >
              <RefreshCw aria-hidden />
              Try again
            </Button>
          </div>
        ) : null}

        {state.status === "ready" ? (
          <Ready me={state.me} data={state.data} days={days} onDays={setDays} />
        ) : null}
      </main>
    </>
  );
}

function Ready({
  me,
  data,
  days,
  onDays,
}: {
  me: Me;
  data: Overview;
  days: number;
  onDays: (days: number) => void;
}) {
  const t = data.totals;
  const everUsed = t.checks > 0;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-fg">
            {data.workspace}
          </h1>
          <p className="mt-1 text-sm text-subtle">
            {data.platform === "slack" ? (
              <>
                {data.members_connected}{" "}
                {data.members_connected === 1 ? "person has" : "people have"}{" "}
                connected their Slack account.
              </>
            ) : (
              // Discord has nothing to connect: the whole server can use it.
              "Everyone on the server can use /remindly."
            )}
          </p>
        </div>
        {/* Filters in one row above the charts. */}
        <div role="group" aria-label="Period" className="flex gap-1">
          {RANGES.map((range) => (
            <Button
              key={range.days}
              size="sm"
              variant={range.days === days ? "secondary" : "ghost"}
              aria-pressed={range.days === days}
              onClick={() => onDays(range.days)}
            >
              {range.label}
            </Button>
          ))}
        </div>
      </div>

      {!everUsed ? (
        <Empty days={days} platform={data.platform} />
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <StatTile
              label="Checks run"
              value={String(t.checks)}
              hint={`${t.skipped} too casual to check.`}
            />
            <StatTile
              label="Found something"
              value={String(t.nudged)}
              hint={`${t.clean} had nothing missing.`}
            />
            <StatTile
              label="Nudges taken"
              value={percent(t.acted_on)}
              hint={`${t.added} of ${t.nudges} added to the message.`}
            />
            <StatTile
              label="Typical check"
              value={duration(t.median_latency_ms)}
              hint="Median, start to finish."
            />
          </div>

          {/* One day is a one-bar chart: the tiles above already say it better. */}
          {data.daily.length > 1 ? <DailyChart days={data.daily} /> : null}
          {data.kinds.length > 0 ? <KindsChart kinds={data.kinds} /> : null}

          <TableView data={data} />
        </>
      )}

      {me.is_admin ? (
        <DangerZone
          workspace={data.workspace}
          workspaceId={me.workspace_id}
          platform={data.platform}
        />
      ) : null}
    </div>
  );
}

function Empty({ days, platform }: { days: number; platform: string }) {
  return (
    <div className="rounded-2xl border border-border bg-canvas p-8 text-center">
      <h2 className="text-[0.95rem] font-semibold text-fg">
        Nothing in the last {days} days
      </h2>
      <p className="mx-auto mt-2 max-w-sm text-sm leading-relaxed text-subtle">
        Run <code className="text-fg">/remindly</code> in{" "}
        {platform === "discord" ? "Discord" : "Slack"} before you post
        something, and what it finds will show up here.
      </p>
    </div>
  );
}

function Loading() {
  return (
    <div className="space-y-5">
      <div className="h-9 w-56 animate-pulse rounded-lg bg-raised" />
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="h-28 animate-pulse rounded-2xl bg-raised" />
        ))}
      </div>
      <div className="h-64 animate-pulse rounded-2xl bg-raised" />
      <span className="sr-only">Loading your dashboard…</span>
    </div>
  );
}
