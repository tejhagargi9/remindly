import type { MetadataRoute } from "next";
import { absoluteUrl } from "@/lib/seo";
import { site } from "@/lib/site";

export default function robots(): MetadataRoute.Robots {
  return {
    // The dashboard is signed-in only and has nothing to offer a crawler.
    // Its pages carry noindex as well, for anything that ignores this.
    rules: [{ userAgent: "*", allow: "/", disallow: "/app" }],
    sitemap: absoluteUrl("/sitemap.xml"),
    host: site.url,
  };
}
