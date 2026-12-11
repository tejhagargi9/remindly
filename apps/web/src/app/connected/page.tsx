import type { Metadata } from "next";
import Link from "next/link";
import { ClearReinstall } from "@/components/dashboard/clear-reinstall";
import { buttonVariants } from "@/components/ui/button";
import { site } from "@/lib/site";
import { cn } from "@/lib/utils";

/**
 * Where Slack sends people once Remindly is installed.
 *
 * Without it they land on Bolt's default "Installation successful!" page: no
 * next step, no way back, and no hint that the thing to do now is type a
 * slash command. The install is the easy half; this page is the other half.
 */
export const metadata: Metadata = {
  title: "You're connected",
  // Neutral: this page serves Slack workspaces and Discord servers both.
  description: "Remindly is installed. Here's how to use it.",
  robots: { index: false, follow: true },
};

const steps = [
  "Open any channel and start typing the message you were about to send.",
  "Run /remindly and paste it in. Remindly checks it against what the team already said.",
  "Add anything it found that you'd missed, then send.",
];

/** Slack installs a workspace, Discord a server. Saying the wrong one reads
 *  like the page was written for someone else. */
const PLATFORMS = {
  discord: {
    place: "server",
    connects: "Everyone on the server can use it right away.",
  },
  slack: {
    place: "workspace",
    connects:
      "Your own account is connected too, so you can use it straight away. Everyone else on the team connects the first time they run it.",
  },
} as const;

export default async function ConnectedPage({
  searchParams,
}: {
  searchParams: Promise<{ platform?: string }>;
}) {
  const { platform } = await searchParams;
  const copy = platform === "discord" ? PLATFORMS.discord : PLATFORMS.slack;
  return (
    <main id="main" className="mx-auto max-w-2xl px-5 py-20 sm:px-8 sm:py-28">
      <ClearReinstall platform={platform} />
      <p className="text-sm font-medium text-lime-text">Installed</p>
      <h1 className="mt-2 text-balance text-3xl font-semibold tracking-tight text-fg sm:text-4xl">
        Remindly is in your {copy.place}.
      </h1>
      <p className="mt-4 text-pretty text-[1.05rem] leading-relaxed text-subtle">
        {copy.connects}
      </p>

      <ol className="mt-10 space-y-5">
        {steps.map((step, i) => (
          <li key={step} className="flex gap-4">
            <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-raised text-sm font-medium text-fg">
              {i + 1}
            </span>
            <p className="text-[0.95rem] leading-relaxed text-fg/85">{step}</p>
          </li>
        ))}
      </ol>

      <div className="mt-10 flex flex-wrap items-center gap-3">
        <a
          href={site.dashboardUrl}
          className={cn(buttonVariants({ size: "lg" }), "rounded-full")}
        >
          Open your dashboard
        </a>
        <Link
          href="/"
          className={cn(
            buttonVariants({ variant: "ghost", size: "lg" }),
            "rounded-full",
          )}
        >
          Back to the site
        </Link>
      </div>

      <p className="mt-8 text-sm leading-relaxed text-subtle">
        Remindly never stores your drafts or the text of what it suggests.{" "}
        <Link
          href="/privacy"
          className="text-lime-text underline underline-offset-2"
        >
          What it keeps
        </Link>
      </p>
    </main>
  );
}
