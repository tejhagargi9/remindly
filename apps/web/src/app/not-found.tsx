import type { Metadata } from "next";
import Link from "next/link";
import { SiteFooter } from "@/components/site/site-footer";
import { BrandMark } from "@/components/site/brand-mark";
import { SiteHeader } from "@/components/site/site-header";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

// Next.js serves this with a 404 status. Keep it out of the index.
export const metadata: Metadata = {
  title: "Page not found",
  robots: { index: false, follow: true },
};

export default function NotFound() {
  return (
    <div className="overflow-x-clip">
      <SiteHeader />
      <main id="main" className="relative overflow-hidden">
        <BrandMark className="pointer-events-none absolute -right-[6%] top-1/2 hidden aspect-square w-[min(42vw,36rem)] -translate-y-1/2 opacity-[0.07] lg:block" />
        <div className="relative mx-auto max-w-6xl px-5 pt-16 pb-32 sm:px-8 sm:pt-24">
          <h1 className="text-[clamp(2.5rem,6vw,4.5rem)] leading-[1.05] font-semibold tracking-[-0.035em] text-fg">
            This page doesn&apos;t exist.
          </h1>
          <p className="mt-6 max-w-xl text-lg leading-relaxed text-fg/75">
            The link may be old or mistyped. Everything about Remindly starts from the home page.
          </p>
          <div className="mt-10 flex flex-wrap gap-3">
            <Link
              href="/"
              className={cn(
                buttonVariants(),
                "h-11 rounded-full bg-primary text-primary-foreground px-5 text-[0.95rem] hover:bg-primary/85",
              )}
            >
              Go to the home page
            </Link>
            <Link
              href="/security"
              className={cn(
                buttonVariants({ variant: "outline" }),
                "h-11 rounded-full border-fg/15 bg-surface px-5 text-[0.95rem]",
              )}
            >
              Read about security
            </Link>
          </div>
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
