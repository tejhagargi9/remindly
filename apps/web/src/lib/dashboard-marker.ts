/**
 * A hint, on this site's own domain, that someone is signed in.
 *
 * The real session cookie belongs to the API's domain and is HttpOnly, so the
 * website can't see it. Without something it *can* see, gating the landing
 * page would mean calling the API on every visit — a cross-origin request for
 * every anonymous visitor, on the one page that has to be fast.
 *
 * So the dashboard writes this when it loads and clears it when the session
 * ends. It carries no identity and grants nothing: forging it gets you to the
 * dashboard's sign-in screen, which is where you'd already be.
 */
export const MARKER = "remindly_dash";

/** Production serves the site and the dashboard from two hosts of one domain. */
const domain = process.env.NEXT_PUBLIC_COOKIE_DOMAIN;

function write(value: string, maxAge: number) {
  if (typeof document === "undefined") return;
  const parts = [
    `${MARKER}=${value}`,
    "path=/",
    `max-age=${maxAge}`,
    "samesite=lax",
    ...(domain ? [`domain=${domain}`] : []),
    ...(window.location.protocol === "https:" ? ["secure"] : []),
  ];
  document.cookie = parts.join("; ");
}

export const markSignedIn = () => write("1", 60 * 60 * 24 * 30);

export const clearSignedIn = () => write("", 0);

/**
 * Set when a Slack workspace's data is deleted from the dashboard, cleared
 * once Remindly is installed there again. While it's set, the sign-in page
 * offers to install rather than sign in: signing in first only adds Slack's
 * "Accept and Continue" screen before the install page anyway.
 */
const SLACK_REINSTALL = "remindly_slack_reinstall";

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null; // Storage disabled: fall back to the normal sign-in.
  }
}

export const markSlackReinstall = () => storage()?.setItem(SLACK_REINSTALL, "1");

export const clearSlackReinstall = () => storage()?.removeItem(SLACK_REINSTALL);

export const needsSlackReinstall = () => storage()?.getItem(SLACK_REINSTALL) === "1";
