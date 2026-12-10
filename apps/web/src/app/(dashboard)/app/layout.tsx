import type { Metadata } from "next";

/**
 * The dashboard is signed-in only: it has nothing to offer a crawler, and its
 * URLs shouldn't turn up in search. robots.ts disallows the path as well, for
 * crawlers that never fetch the page to read this.
 */
export const metadata: Metadata = {
  title: "Dashboard",
  robots: { index: false, follow: false, nocache: true },
};

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  return <div className="min-h-dvh bg-surface">{children}</div>;
}
