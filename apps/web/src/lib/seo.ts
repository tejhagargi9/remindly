import type { Metadata } from "next";
import { site } from "./site";

/**
 * Every page builds its metadata through `pageMetadata` so it always gets a
 * unique title, description, canonical URL and matching Open Graph / Twitter
 * tags. Next.js merges metadata shallowly: a page that sets `openGraph` on its
 * own would drop the root values, so don't hand-roll it.
 */
export function pageMetadata({
  title,
  description,
  path,
}: {
  /** Page title without the brand; the root template appends " · Remindly". Omit for the home page. */
  title?: string;
  /** 120–160 characters, written for people, with the page's main keywords. */
  description: string;
  /** Path starting with "/", no trailing slash (except the home page "/"). */
  path: string;
}): Metadata {
  const fullTitle = title ? `${title} · ${site.name}` : site.defaultTitle;
  return {
    ...(title ? { title } : { title: { absolute: site.defaultTitle } }),
    description,
    alternates: { canonical: path },
    openGraph: {
      type: "website",
      siteName: site.name,
      locale: "en_US",
      url: path,
      title: fullTitle,
      description,
      // A page-level openGraph object replaces the inherited one, image included,
      // so set the brand-kit share image explicitly.
      images: [ogImage],
    },
    twitter: {
      card: "summary_large_image",
      title: fullTitle,
      description,
      images: [ogImage],
    },
  };
}

/** Brand-kit share image (public/og-image-1200x630.png), used for Open Graph and X. */
const ogImage = {
  url: "/og-image-1200x630.png",
  width: 1200,
  height: 630,
  alt: "Remindly: catch what you forgot before you hit send, in Slack and Discord.",
};

/** Absolute URL for a path on the marketing site. */
export function absoluteUrl(path = "/") {
  return new URL(path, site.url).toString();
}

/**
 * Public pages, used by sitemap.ts. Add every new indexable page here.
 * The dashboard (/app) is deliberately absent: it is signed-in only.
 */
export const publicPages: { path: string; changeFrequency: "weekly" | "monthly" | "yearly"; priority: number }[] = [
  { path: "/", changeFrequency: "weekly", priority: 1 },
  { path: "/how-it-works", changeFrequency: "monthly", priority: 0.7 },
  { path: "/security", changeFrequency: "monthly", priority: 0.6 },
  { path: "/privacy", changeFrequency: "yearly", priority: 0.4 },
  { path: "/terms", changeFrequency: "yearly", priority: 0.3 },
];
