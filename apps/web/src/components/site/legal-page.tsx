import { site } from "@/lib/site";
import { SiteFooter } from "./site-footer";
import { SiteHeader } from "./site-header";

export function LegalPage({
  title,
  intro,
  toc,
  children,
}: {
  title: string;
  intro: React.ReactNode;
  toc: { id: string; label: string }[];
  children: React.ReactNode;
}) {
  return (
    <>
      <div className="relative overflow-hidden border-b border-border/70">
        <div className="aurora opacity-60" aria-hidden />
        <SiteHeader />
        <div className="relative mx-auto max-w-6xl px-5 pt-12 pb-16 sm:px-8 sm:pt-20">
          <h1 className="font-serif text-[clamp(3rem,7vw,5.5rem)] leading-none tracking-[-0.02em] text-ink italic">
            {title}
          </h1>
          <div className="mt-6 max-w-2xl text-lg leading-relaxed text-ink/75">{intro}</div>
          <p className="mt-6 text-sm text-slate">Last updated {site.legalUpdated}</p>
        </div>
      </div>

      <main id="main" className="mx-auto grid max-w-6xl gap-12 px-5 py-16 sm:px-8 lg:grid-cols-[14rem_minmax(0,1fr)] lg:py-20">
        <nav aria-label="On this page" className="hidden lg:block">
          <ul className="sticky top-8 space-y-2.5 border-l border-border pl-4 text-sm">
            {toc.map((t) => (
              <li key={t.id}>
                <a href={`#${t.id}`} className="text-slate transition-colors hover:text-ink">
                  {t.label}
                </a>
              </li>
            ))}
          </ul>
        </nav>
        <article className="legal max-w-[68ch]">{children}</article>
      </main>

      <SiteFooter />
    </>
  );
}
