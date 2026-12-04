import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Lets audits build into a separate folder (NEXT_DIST_DIR=.next-audit) without
  // overwriting the .next folder a running `next dev` is using.
  distDir: process.env.NEXT_DIST_DIR || ".next",
  poweredByHeader: false,
  // One canonical form for every URL: no trailing slash (Next.js 308-redirects "/privacy/" to "/privacy").
  trailingSlash: false,

  async redirects() {
    return [
      // www -> apex, so search engines index one host.
      {
        source: "/:path*",
        has: [{ type: "host", value: "www.remindly.space" }],
        destination: "https://remindly.space/:path*",
        statusCode: 301,
      },
      // Common alternative URLs for the legal pages.
      { source: "/privacy-policy", destination: "/privacy", statusCode: 301 },
      { source: "/terms-of-service", destination: "/terms", statusCode: 301 },
      { source: "/tos", destination: "/terms", statusCode: 301 },
      { source: "/legal/privacy", destination: "/privacy", statusCode: 301 },
      { source: "/legal/terms", destination: "/terms", statusCode: 301 },
    ];
  },
};

export default nextConfig;
