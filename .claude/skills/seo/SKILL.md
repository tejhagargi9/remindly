---
name: seo
description: SEO checklist and conventions for the Remindly website (apps/web, Next.js App Router). Use whenever adding or changing a public page, its copy, headings, links, images or metadata, or when asked to audit or improve SEO, social sharing previews, structured data or Core Web Vitals.
---

# SEO for the Remindly site

The marketing site lives in `apps/web` (Next.js App Router, statically rendered). It currently scores **100 for SEO, Best Practices and Accessibility** in Lighthouse on every page. Keep it there: every new page or change must pass the checklist below.

## Where things live

| Concern | File |
|---|---|
| Site name, default title, description, URL | `src/lib/site.ts` |
| Per-page metadata helper, sitemap page list | `src/lib/seo.ts` (`pageMetadata`, `publicPages`) |
| Root metadata (title template, robots) | `src/app/layout.tsx` |
| JSON-LD schemas + `<JsonLd>` component | `src/components/seo/json-ld.tsx` |
| FAQ content (visible FAQ **and** FAQPage schema) | `src/lib/faq.ts` |
| robots.txt / sitemap.xml / web manifest | `src/app/robots.ts`, `sitemap.ts`, `manifest.ts` |
| Social share image (1200×630, brand kit) | `public/og-image-1200x630.png`, wired in `pageMetadata` |
| Favicons / app icons (brand kit) | `src/app/favicon.ico`, `icon.svg`, `apple-icon.png`; Android icons in `public/`; `src/app/manifest.ts` |
| Logo (brand kit, used as-is) | `public/brand/remindly-logo-light.svg` via `components/site/wordmark.tsx` |
| Branded 404 (noindex) | `src/app/not-found.tsx` |
| 301 redirects, www → apex, no trailing slash | `next.config.ts` |
| Long-form page layout (h1, breadcrumbs JSON-LD) | `src/components/site/legal-page.tsx` |

## Adding a new public page: checklist

1. **Metadata through the helper, never hand-rolled.**
   ```ts
   export const metadata = pageMetadata({
     title: "Pricing",               // brand is appended by the template: "Pricing · Remindly"
     path: "/pricing",               // canonical; leading slash, no trailing slash
     description: "…",               // 120–160 chars, plain language, main keywords (Slack, Discord, AI, message, before you send)
   });
   ```
   Why: Next.js merges metadata shallowly. A page that sets its own `openGraph` drops the inherited share image. `pageMetadata` always sets canonical, Open Graph and Twitter tags, including the brand-kit image.
2. **Add it to `publicPages` in `src/lib/seo.ts`** so it appears in `sitemap.xml`. Pages that should not be indexed (thank-you pages, OAuth callbacks like `/connected/*`) get `robots: { index: false }` instead and are left out of the sitemap.
3. **Exactly one `<h1>`** per page, then `h2` → `h3` in order with no skipped levels. Headings describe the content. Don't pick heading levels for their size; style with classes instead.
4. **Semantic structure:** wrap the page in `<div className="overflow-x-clip">` containing `<SiteHeader />`, then `<main id="main">` with **all** page content, then `<SiteFooter />`. Use `<section aria-labelledby>`, `<article>`, `<nav aria-label>`, lists for lists, and `<dl>` for term/definition pairs. The skip link in the layout targets `#main`.
5. **Keywords in real content:** say "Slack", "Discord", "/remindly" and "before you send" where they naturally belong in headings and body copy. No keyword stuffing, no hidden text, no `meta keywords`.
6. **Internal links:** link new pages from the header, footer or a relevant section with descriptive anchor text ("Read how we handle your data", not "click here"). Use `next/link` for internal routes.
7. **Structured data where it's true:** render `<JsonLd data={…} />` from `json-ld.tsx`. The home page has Organization, WebSite, SoftwareApplication and FAQPage; subpages using `LegalPage` get a BreadcrumbList automatically. For other subpages, add `breadcrumbSchema(title, path)`. Schema must match visible content. FAQ schema only for questions and answers that are on the page, which is why both come from `src/lib/faq.ts`. If the price changes, update `offers` in `softwareApplicationSchema`.
8. **Images:** always `next/image` with meaningful `alt` (or `alt=""` if purely decorative), explicit `width`/`height` or `fill` + sized parent (no layout shift), and `priority` only for an above-the-fold hero image (the LCP element). Put images in `public/` or import them statically so they're optimized. Use SVG for logos and icons, and inline brand marks from `components/site/brand-icons.tsx`.
9. **Performance (Core Web Vitals):** keep pages static (no `cookies()`/`headers()`/uncached fetches in page components). Use `"use client"` only for leaf components that need it. Fonts come only from `next/font` in `layout.tsx` (self-hosted, `display: swap`), so don't add `<link>` font tags. Reserve space for anything that appears late (see the demo's invisible "ghost" layer) to keep CLS at 0. Lazy-load heavy below-the-fold widgets with `next/dynamic`.
10. **Light only:** there is no dark theme or toggle. Use the tokens (`bg-canvas`, `bg-surface`, `text-fg`, `text-subtle`, `bg-primary text-primary-foreground` for primary buttons, `text-lime` for large accents, `text-lime-text` for small accent text) rather than hard-coded colours. Tailwind's `dark:` variant is pinned to a `.dark` class that's never set, so OS dark mode doesn't affect the site.
11. **Accessibility affects ranking and Lighthouse:** text contrast ≥ 4.5:1. Body text `text-fg`, secondary text `text-subtle` at full strength (don't dim it with `/NN` or `opacity-*`). Small lime text must use `text-lime-text` (#406000), never `text-lime` (#5E8C00 is 4.0:1 on white). Bright lime #C6F432 only on black. Also: visible focus, `aria-hidden` on decorative elements (like `BrandMark`), and a text alternative for anything only visual (see the demo's `sr-only` figcaption).
12. **URLs:** lowercase, hyphenated, no trailing slash, no query strings for content. If a URL ever changes, add a 301 in `next.config.ts` `redirects()` (use `statusCode: 301`).

## Verifying

**Your dev server may be running.** Never run plain `npm run build` while `next dev` is up: it overwrites `.next` and breaks the dev server. Instead:

```bash
cd apps/web
npx tsc --noEmit && npm run lint              # safe while dev runs

# Check the server-rendered HTML (what Google sees) against the dev server:
curl -s localhost:3000/<path> | grep -oE '<title>[^<]*</title>|<meta name="description"[^>]*>|<link rel="canonical"[^>]*>|<meta property="og:[a-z:]*"[^>]*>'
curl -s localhost:3000/<path> | grep -c '<h1'   # must be 1
curl -s localhost:3000/robots.txt; curl -s localhost:3000/sitemap.xml

# Production build in a separate folder + Lighthouse (dev scores are meaningless for performance):
NEXT_DIST_DIR=.next-audit npm run build
NEXT_DIST_DIR=.next-audit npx next start -p 3124 &
CHROME_PATH="C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe" \
  npx lighthouse@12 http://localhost:3124/<path> --quiet --chrome-flags="--headless=new" --output=json --output-path=lh.json
# then stop the server and clean up:
rm -rf .next-audit && git checkout -- tsconfig.json   # the audit build adds .next-audit to tsconfig "include"
```

Targets: SEO 100, Accessibility 100, Best Practices 100, Performance ≥ 90 on mobile, CLS < 0.1, LCP < 2.5 s.

In dev, `og:image` shows a `localhost` URL. That's expected; production uses `https://remindly.space`.

After deploy, validate with Google's Rich Results Test (structured data), the Schema.org validator, and a share preview (e.g. opengraph.xyz or LinkedIn Post Inspector).

## Pending (update when done)

- **Brand kit updates:** if the kit changes, re-copy its `favicon/`, `social/og-image-1200x630.png`, `png/remindly-icon-512.png` and `svg/remindly-logo-*.svg` over the files listed above. Don't redraw or recolour them.

- **Search Console:** verify the domain, submit `https://remindly.space/sitemap.xml`.
- **Hosting:** the www → apex redirect in `next.config.ts` only fires if the `www` host reaches this app; mirror it at the DNS/CDN level once hosting is chosen.
- **Social profiles:** when Remindly has X/LinkedIn/GitHub pages, add them as `sameAs` in `organizationSchema`.
