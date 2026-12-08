import Link from "next/link";
import { site } from "@/lib/site";
import { InstallButtons } from "./install-buttons";
import { Wordmark } from "./wordmark";

const links = [
  { href: "/#how-it-works", label: "How it works" },
  { href: "/#install", label: "Install" },
  { href: "/security", label: "Security" },
  // Someone who installed last week shouldn't have to remember a subdomain.
  { href: site.dashboardUrl, label: "Dashboard" },
];

export function SiteHeader() {
  return (
    <header className="relative z-20">
      <div className="mx-auto flex h-20 max-w-6xl items-center justify-between gap-6 px-5 sm:px-8">
        <Wordmark />
        <nav aria-label="Main" className="hidden items-center gap-8 md:flex">
          {links.map((l) => (
            <Link
              key={l.href}
              href={l.href}
              className="text-[0.95rem] text-fg/70 transition-colors hover:text-fg"
            >
              {l.label}
            </Link>
          ))}
        </nav>
        <InstallButtons size="sm" className="hidden sm:flex" />
      </div>
    </header>
  );
}
