import { breadcrumbSchema, JsonLd } from "@/components/seo/json-ld";
import { site } from "@/lib/site";
import { BrandMark } from "./brand-mark";
import { SiteFooter } from "./site-footer";
import { SiteHeader } from "./site-header";

export function LegalPage({
  title,
  path,
  intro,
  toc,
  children,
}: {
  title: string;
  /** Canonical path, e.g. "/privacy". Used for breadcrumb structured data. */
  path: string;
  intro: React.ReactNode;
  toc: { id: string; label: string }[];
  children: React.ReactNode;
}) {
  return (
    <div className="overflow-x-clip">
      <JsonLd data={breadcrumbSchema(title, path)} />
      <SiteHeader />

      <main id="main">
        <article>
          <header className="relative overflow-hidden border-b border-border/70">
            <BrandMark className="pointer-events-none absolute -right-[6%] top-1/2 hidden aspect-square w-[min(42vw,36rem)] -translate-y-1/2 opacity-[0.07] lg:block" />
            <div className="relative mx-auto max-w-6xl px-5 pt-12 pb-16 sm:px-8 sm:pt-20">
              <h1 className="text-[clamp(2.5rem,6vw,4.5rem)] leading-[1.05] font-semibold tracking-[-0.035em] text-fg">
                {title}
              </h1>
              <div className="mt-6 max-w-2xl text-lg leading-relaxed text-fg/75">{intro}</div>
              <p className="mt-6 text-sm text-subtle">Last updated {site.legalUpdated}</p>
            </div>
          </header>

          <div className="mx-auto grid max-w-6xl gap-12 px-5 py-16 sm:px-8 lg:grid-cols-[14rem_minmax(0,1fr)] lg:py-20">
            <nav aria-label="On this page" className="hidden lg:block">
              <ul className="sticky top-8 space-y-2.5 border-l border-border pl-4 text-sm">
                {toc.map((t) => (
                  <li key={t.id}>
                    <a href={`#${t.id}`} className="text-subtle transition-colors hover:text-fg">
                      {t.label}
                    </a>
                  </li>
                ))}
              </ul>
            </nav>
            <div className="legal max-w-[68ch]">{children}</div>
          </div>
        </article>
      </main>

      <SiteFooter />
    </div>
  );
}
