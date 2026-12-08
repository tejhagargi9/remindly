import { type NextRequest, NextResponse } from "next/server";

/**
 * app.remindly.space serves the dashboard from this same project.
 *
 * The dashboard lives at /app, and this maps the host onto that path so the
 * promised URL works without a second deployment. The marketing site keeps
 * remindly.space/app working too, which is what local development uses: there
 * is no app.localhost to point a browser at.
 */
const DASHBOARD_HOST = "app.remindly.space";

export function middleware(request: NextRequest) {
  const host = request.headers.get("host")?.split(":")[0];
  if (host !== DASHBOARD_HOST) return NextResponse.next();

  const url = request.nextUrl.clone();
  // Already rewritten (an internal navigation), or something that isn't a page.
  if (url.pathname === "/app" || url.pathname.startsWith("/app/")) return NextResponse.next();
  url.pathname = `/app${url.pathname === "/" ? "" : url.pathname}`;
  return NextResponse.rewrite(url);
}

export const config = {
  // Everything except Next's own assets and the files served from /public.
  matcher: ["/((?!_next/|.*\.[\w]+$).*)"],
};
