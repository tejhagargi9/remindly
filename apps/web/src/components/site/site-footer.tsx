import Link from "next/link";
import { site } from "@/lib/site";
import { Wordmark } from "./wordmark";

export function SiteFooter() {
  return (
    <footer className="border-t border-border/80 bg-surface">
      <div className="mx-auto grid max-w-6xl gap-10 px-5 py-14 sm:px-8 md:grid-cols-[1.4fr_1fr_1fr]">
        <div className="space-y-3">
          <Wordmark />
          <p className="max-w-xs text-sm leading-relaxed text-subtle">
            Checks your message before you send it in Discord or Slack, and catches what you forgot.
          </p>
        </div>
        <nav aria-label="Product" className="space-y-3 text-sm">
          <p className="font-medium text-fg">Product</p>
          <ul className="space-y-2 text-subtle">
            <li><Link className="hover:text-fg" href="/#how-it-works">How it works</Link></li>
            <li><Link className="hover:text-fg" href="/how-it-works">Setup guide</Link></li>
            <li><Link className="hover:text-fg" href="/#install">Install</Link></li>
            <li><Link className="hover:text-fg" href="/#faq">FAQ</Link></li>
            <li><a className="hover:text-fg" href={site.dashboardUrl}>Dashboard</a></li>
          </ul>
        </nav>
        <nav aria-label="Legal" className="space-y-3 text-sm">
          <p className="font-medium text-fg">Trust</p>
          <ul className="space-y-2 text-subtle">
            <li><Link className="hover:text-fg" href="/security">Security</Link></li>
            <li><Link className="hover:text-fg" href="/privacy">Privacy policy</Link></li>
            <li><Link className="hover:text-fg" href="/terms">Terms of service</Link></li>
            <li><a className="hover:text-fg" href={`mailto:${site.contactEmail}`}>{site.contactEmail}</a></li>
          </ul>
        </nav>
      </div>
      <div className="mx-auto max-w-6xl px-5 pb-10 text-xs text-subtle sm:px-8">
        © 2026 {site.owner}. Discord and Slack are trademarks of their respective owners.
      </div>
    </footer>
  );
}
