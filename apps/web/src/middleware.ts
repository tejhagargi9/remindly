import { type NextRequest, NextResponse } from "next/server";
import { MARKER } from "@/lib/dashboard-marker";

/**
 * Two jobs, both about which page a host or a visitor should get.
 *
 * app.remindly.space serves the dashboard from this same project. The
 * dashboard lives at /app, and this maps the host onto that path so the
 * promised URL works without a second deployment. The marketing site keeps
 * remindly.space/app working too, which is what local development uses: there
 * is no app.localhost to point a browser at.
 *
 * And someone already signed in doesn't want the pitch. The landing page
 * sends them to the dashboard instead, decided here rather than in the page
 * so there's no flash of marketing before the redirect. The marker is a hint
 * the dashboard writes, not a credential — see lib/dashboard-marker.
 */
const DASHBOARD_HOST = "app.remindly.space";

/** Pages that exist to be someone's first look at Remindly. */
const FOR_NEWCOMERS = new Set(["/", "/connected"]);

/** Locally "/app"; in production the dashboard's own host. */
const DASHBOARD_URL =
  process.env.NEXT_PUBLIC_DASHBOARD_URL ?? "https://app.remindly.space";

export function middleware(request: NextRequest) {
  const host = request.headers.get("host")?.split(":")[0];
  const { pathname } = request.nextUrl;

  if (host === DASHBOARD_HOST) {
    // Already rewritten (an internal navigation), or something that isn't a page.
    if (pathname === "/app" || pathname.startsWith("/app/"))
      return NextResponse.next();
    // Installing ends here, because the API only knows PUBLIC_APP_URL. The
    // page it wants is the website's, which has no copy under /app.
    if (pathname === "/connected") return NextResponse.next();
    const url = request.nextUrl.clone();
    url.pathname = `/app${pathname === "/" ? "" : pathname}`;
    return NextResponse.rewrite(url);
  }

  if (FOR_NEWCOMERS.has(pathname) && request.cookies.has(MARKER)) {
    // Relative in development, where the dashboard shares this origin.
    const to = DASHBOARD_URL.startsWith("/")
      ? new URL(DASHBOARD_URL, request.url)
      : new URL(DASHBOARD_URL);
    return NextResponse.redirect(to, 307);
  }

  return NextResponse.next();
}

export const config = {
  // Everything except Next's own assets and the files served from /public.
  // Doubled backslashes: in a plain string "\." is just "." and "\w" is "w",
  // which left every file but those ending in "w" running through here.
  matcher: ["/((?!_next/|.*\\.\\w+$).*)"],
};
