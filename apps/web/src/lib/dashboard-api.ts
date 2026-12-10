/**
 * The dashboard's half of the API (apps/api/src/remindly_api/dashboard).
 *
 * Every call carries the session cookie, which lives on the API's domain, so
 * these run in the browser rather than on the server: a server render has no
 * cookie to send. The dashboard is signed-in only, so there is nothing to
 * gain from rendering it ahead of time anyway.
 */

/** Where the API lives. Same site as the dashboard in production. */
export const apiUrl = (
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"
).replace(/\/$/, "");

export const signInUrl = `${apiUrl}/auth/slack/login`;
export const discordSignInUrl = `${apiUrl}/auth/discord/login`;

/**
 * Development only. A free ngrok tunnel answers anything that looks like a
 * browser with its own warning page, which has no CORS headers on it, so the
 * call fails before it ever reaches the API — and fails as a CORS error,
 * which points at the wrong thing entirely. This header skips the warning.
 * Production isn't tunnelled, so nothing is sent and no preflight is paid for.
 */
const TUNNEL_HEADERS: Record<string, string> =
  /\.ngrok[\w.-]*\.(dev|io|app)$/.test(
    new URL(apiUrl, "http://localhost").hostname,
  )
    ? { "ngrok-skip-browser-warning": "1" }
    : {};

/** One of the workspaces a sign-in may look at. */
export type Workspace = { id: string; name: string; platform: string };

export type Me = {
  user_id: string;
  name: string;
  workspace: string;
  workspace_id: string;
  platform: string;
  is_admin: boolean;
  signed_in_at: string;
  /** One for Slack; for Discord, every server shared with Remindly. */
  workspaces: Workspace[];
  /** Which platforms this session has signed in to ("slack", "discord"). */
  platforms: string[];
};

export type Totals = {
  checks: number;
  skipped: number;
  clean: number;
  nudged: number;
  nudges: number;
  added: number;
  not_useful: number;
  passed_over: number;
  acted_on: number;
  median_latency_ms: number;
};

export type KindRow = {
  kind: string;
  shown: number;
  added: number;
  acted_on: number;
};
export type DayRow = { day: string; checks: number; nudged: number };

export type Overview = {
  workspace: string;
  platform: string;
  days: number;
  members_connected: number;
  totals: Totals;
  kinds: KindRow[];
  daily: DayRow[];
};

/** Not signed in. The caller shows the sign-in screen rather than an error. */
export class SignedOut extends Error {
  constructor() {
    super("Signed out");
    this.name = "SignedOut";
  }
}

/** Something the person can't fix by signing in again. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${apiUrl}${path}`, {
      ...init,
      credentials: "include",
      headers: {
        accept: "application/json",
        ...TUNNEL_HEADERS,
        ...init.headers,
      },
    });
  } catch {
    // Wrong API URL, server down, blocked by the browser: all look alike here.
    throw new ApiError("Can't reach Remindly right now.", 0);
  }
  if (response.status === 401) throw new SignedOut();
  if (!response.ok) {
    throw new ApiError(await detail(response), response.status);
  }
  return (await response.json()) as T;
}

/** The API's own words where it has them, since they say what to do next. */
async function detail(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string" && body.detail) return body.detail;
  } catch {
    // Not JSON. Fall through to something generic.
  }
  return response.status === 403
    ? "You don't have permission to do that."
    : "Something went wrong.";
}

/**
 * Which workspace to read. Omitted, the API uses the one you signed in to.
 * The API checks it against the session either way: this is a request, not a
 * claim.
 */
const pick = (workspace?: string) =>
  workspace ? `workspace=${encodeURIComponent(workspace)}` : "";

export const getMe = (workspace?: string) =>
  request<Me>(`/dashboard/me?${pick(workspace)}`);

export const getOverview = (days: number, workspace?: string) =>
  request<Overview>(`/dashboard/overview?days=${days}&${pick(workspace)}`);

export const signOut = () =>
  request<{ ok: boolean }>("/auth/logout", { method: "POST" });

export const wipeWorkspace = (workspace?: string) =>
  request<{ wiped: boolean; sessions_ended: number }>(
    `/dashboard/data?${pick(workspace)}`,
    {
      method: "DELETE",
    },
  );
