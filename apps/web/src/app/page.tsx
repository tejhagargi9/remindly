import type { Metadata } from "next";
import Link from "next/link";
import { RemindlyDemo } from "@/components/landing/remindly-demo";
import { DiscordLogo, SlackLogo } from "@/components/site/brand-icons";
import { BrandMark } from "@/components/site/brand-mark";
import { InstallButtons } from "@/components/site/install-buttons";
import { SiteFooter } from "@/components/site/site-footer";
import { SiteHeader } from "@/components/site/site-header";
import {
  faqSchema,
  JsonLd,
  organizationSchema,
  softwareApplicationSchema,
  websiteSchema,
} from "@/components/seo/json-ld";
import { buttonVariants } from "@/components/ui/button";
import { faqs } from "@/lib/faq";
import { pageMetadata } from "@/lib/seo";
import { site } from "@/lib/site";
import { cn } from "@/lib/utils";

export const metadata: Metadata = pageMetadata({
  path: "/",
  description: site.description,
});

const steps = [
  {
    title: "Write your message as usual",
    body: "In any channel, the way you already do. Remindly isn't watching your drafts.",
  },
  {
    title: "Run /remindly",
    body: "Type /remindly with your message. Remindly checks what your team has already said about it.",
  },
  {
    title: "Add what's missing, then send",
    body: "You get up to three private nudges, each with the message it came from. Add the ones you want and send.",
  },
];

const catches = [
  {
    nudge: "Release posts here always include a rollback plan. Yours doesn't.",
    source: "Asked for in 9 of the last 10 releases in #deploys",
  },
  {
    nudge: "The launch date moved to the 18th. Your message still says the 11th.",
    source: "Updated by Sam in #launch, last Friday",
  },
  {
    nudge: "You promised Dana the API docs with this release.",
    source: "Your reply in #partners, 9 Nov",
  },
  {
    nudge: "Kai asked whether this covers Safari. Answer that too?",
    source: "Kai in #frontend, this morning",
  },
];

const rules = [
  {
    title: "It only checks when you ask",
    body: "Nothing runs until you type /remindly. No pop-ups while you type.",
  },
  {
    title: "It stays quiet without proof",
    body: "A nudge appears only when something important is missing and Remindly can show the message it came from.",
  },
  {
    title: "It leaves your writing alone",
    body: "No grammar fixes, no tone advice. It only points out context you left out.",
  },
  {
    title: "It never posts without your click",
    body: "You choose what to add and when to send. Nothing goes out on its own.",
  },
];

export default function Home() {
  return (
    <div className="overflow-x-clip">
      <JsonLd data={[organizationSchema, websiteSchema, softwareApplicationSchema, faqSchema]} />
      <SiteHeader />

      <main id="main">
        {/* Hero */}
        <section aria-labelledby="hero-title" className="relative">
          <div className="relative mx-auto max-w-6xl px-5 pt-10 pb-24 sm:px-8 sm:pt-16 lg:pb-32">
            <h1 id="hero-title" className="text-fg">
              <span className="block font-hero-sans text-[clamp(2.6rem,7.4vw,6.4rem)] leading-[0.95] font-light tracking-[-0.035em]">
                Catch what you forgot
              </span>
              <span className="mt-1 block pl-[8vw] font-hero-serif text-[clamp(2.9rem,8.6vw,7.4rem)] leading-[0.95] font-normal tracking-[-0.02em] text-lime italic sm:pl-[14vw]">
                before you hit send.
              </span>
            </h1>

            <div className="mt-14 grid items-start gap-12 lg:mt-20 lg:grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)] lg:gap-16">
              <div className="space-y-8 lg:pt-6">
                <p className="max-w-md text-[1.0625rem] leading-relaxed text-fg/80 sm:text-lg">
                  Run /remindly before you post in Discord or Slack. It flags what your message is
                  missing: the question you didn&apos;t answer, the detail your team always asks
                  for, the decision that changed. It can do this because it remembers your
                  team&apos;s conversations.
                </p>
                <InstallButtons />
                <p className="text-sm text-subtle">
                  Takes a minute to install. Your team runs it with /remindly.
                </p>
              </div>
              <RemindlyDemo />
            </div>
          </div>
        </section>

        {/* How it works */}
        <section id="how-it-works" className="scroll-mt-8 border-t border-border/70">
          <div className="mx-auto max-w-6xl px-5 py-24 sm:px-8 lg:py-32">
            <h2 className="max-w-2xl text-[clamp(2rem,4.4vw,3.4rem)] leading-[1.08] font-semibold tracking-[-0.03em] text-fg">
              One command, right before you post.
            </h2>
            <ol className="mt-16 grid gap-12 md:grid-cols-3 md:gap-10">
              {steps.map((s, i) => (
                <li key={s.title} className="space-y-4">
                  <span className="block text-5xl leading-none font-bold text-lime tabular-nums">
                    {i + 1}
                  </span>
                  <h3 className="text-xl font-medium tracking-tight text-fg">{s.title}</h3>
                  <p className="max-w-xs leading-relaxed text-subtle">{s.body}</p>
                </li>
              ))}
            </ol>
            <p className="mt-14 text-[0.95rem] text-subtle">
              First time setting it up, or helping a teammate?{" "}
              <Link href="/how-it-works" className="font-medium text-fg underline underline-offset-3">
                See the full setup guide
              </Link>
              .
            </p>
          </div>
        </section>

        {/* What it catches */}
        <section className="bg-surface">
          <div className="mx-auto grid max-w-6xl gap-14 px-5 py-24 sm:px-8 lg:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] lg:py-32">
            <div className="space-y-5">
              <h2 className="text-[clamp(2rem,4.4vw,3.4rem)] leading-[1.08] font-semibold tracking-[-0.03em] text-fg">
                The things a busy chat buries.
              </h2>
              <p className="max-w-sm leading-relaxed text-subtle">
                Remindly turns your team&apos;s conversations into memory: who decided what, what
                changed, what was promised, and which questions are still open.
              </p>
            </div>
            <ul className="divide-y divide-border border-y border-border">
              {catches.map((c) => (
                <li key={c.nudge} className="grid gap-2 py-6 sm:grid-cols-[1fr_auto] sm:gap-8">
                  <p className="text-xl leading-snug font-medium text-fg">{c.nudge}</p>
                  <p className="text-sm text-subtle sm:max-w-[13rem] sm:pt-1 sm:text-right">
                    {c.source}
                  </p>
                </li>
              ))}
            </ul>
          </div>
        </section>

        {/* Rules */}
        <section className="border-t border-border/70">
          <div className="mx-auto max-w-6xl px-5 py-24 sm:px-8 lg:py-32">
            <h2 className="max-w-3xl text-[clamp(2rem,4.4vw,3.4rem)] leading-[1.08] font-semibold tracking-[-0.03em] text-fg">
              Built to speak up rarely, and only with proof.
            </h2>
            <dl className="mt-16 grid gap-x-16 gap-y-12 sm:grid-cols-2">
              {rules.map((r) => (
                <div key={r.title} className="border-t border-fg/15 pt-6">
                  <dt className="text-xl font-medium tracking-tight text-fg">{r.title}</dt>
                  <dd className="mt-3 max-w-md leading-relaxed text-subtle">{r.body}</dd>
                </div>
              ))}
            </dl>
          </div>
        </section>

        {/* Install */}
        <section id="install" className="scroll-mt-8 bg-surface">
          <div className="mx-auto max-w-6xl px-5 py-24 sm:px-8 lg:py-32">
            <div className="max-w-2xl space-y-5">
              <h2 className="text-[clamp(2rem,4.4vw,3.4rem)] leading-[1.08] font-semibold tracking-[-0.03em] text-fg">
                Add it to your team in a minute.
              </h2>
              <p className="leading-relaxed text-subtle">
                An admin installs Remindly once. After that, anyone on the team can run /remindly.
              </p>
            </div>

            <div className="mt-16 grid gap-6 lg:grid-cols-2">
              <InstallPanel
                platform="Discord"
                logo={(c) => <DiscordLogo aria-hidden className={c} />}
                buttonLogo={(c) => <DiscordLogo aria-hidden className={c} />}
                href={site.install.discord}
                steps={[
                  "Click Add to Discord.",
                  "On Discord's page, pick your server and click Authorize.",
                  "Run /remindly-setup and choose which channels Remindly should read.",
                ]}
                after="Once channels are chosen, everyone in the server can use /remindly."
              />
              <InstallPanel
                platform="Slack"
                logo={(c) => <SlackLogo aria-hidden className={c} />}
                buttonLogo={(c) => <SlackLogo aria-hidden className={c} />}
                href={site.install.slack}
                steps={[
                  "Click Add to Slack.",
                  "Slack shows what Remindly can access. Click Allow.",
                  "You land on your dashboard, connected.",
                ]}
                after="The first time each person runs /remindly, they click Connect your account once. That lets Remindly search what they can already see and post as them."
              />
            </div>
          </div>
        </section>

        {/* Privacy summary */}
        <section className="border-t border-border/70">
          <div className="mx-auto grid max-w-6xl gap-14 px-5 py-24 sm:px-8 lg:grid-cols-2 lg:py-32">
            <div className="space-y-6">
              <h2 className="text-[clamp(2rem,4.4vw,3.4rem)] leading-[1.08] font-semibold tracking-[-0.03em] text-fg">
                Your team&apos;s words stay your team&apos;s.
              </h2>
              <Link
                href="/security"
                className={cn(
                  buttonVariants({ variant: "outline" }),
                  "h-10 rounded-full border-fg/15 bg-surface px-5",
                )}
              >
                Read how we handle your data
              </Link>
            </div>
            <dl className="space-y-8">
              <PrivacyPoint title="Slack: nothing is stored">
                Messages are searched live for your check, using your own access, and then
                forgotten.
              </PrivacyPoint>
              <PrivacyPoint title="Discord: only the channels you allow">
                An admin chooses which channels Remindly reads. Edit or delete a message and its
                memory changes with it.
              </PrivacyPoint>
              <PrivacyPoint title="Drafts aren't kept">
                The message you check is used for that check only. Secrets like keys and passwords
                are removed before anything reaches an AI model.
              </PrivacyPoint>
              <PrivacyPoint title="Never used for training">
                Your data doesn&apos;t train any model. Admins can wipe everything from the
                dashboard.
              </PrivacyPoint>
            </dl>
          </div>
        </section>

        {/* FAQ */}
        <section id="faq" aria-labelledby="faq-title" className="scroll-mt-8 bg-surface">
          <div className="mx-auto grid max-w-6xl gap-14 px-5 py-24 sm:px-8 lg:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] lg:py-32">
            <h2
              id="faq-title"
              className="text-[clamp(2rem,4.4vw,3.4rem)] leading-[1.08] font-semibold tracking-[-0.03em] text-fg"
            >
              Questions teams ask before installing.
            </h2>
            <div className="divide-y divide-border border-y border-border">
              {faqs.map((f) => (
                <details key={f.question} className="group py-1">
                  <summary className="flex cursor-pointer list-none items-center justify-between gap-6 py-5 [&::-webkit-details-marker]:hidden">
                    <h3 className="text-lg font-medium tracking-tight text-fg">{f.question}</h3>
                    <span
                      aria-hidden
                      className="relative size-4 shrink-0 text-subtle before:absolute before:inset-x-0 before:top-1/2 before:h-px before:bg-current after:absolute after:inset-y-0 after:left-1/2 after:w-px after:bg-current after:transition-transform group-open:after:scale-y-0"
                    />
                  </summary>
                  <p className="max-w-2xl pb-6 leading-relaxed text-subtle">{f.answer}</p>
                </details>
              ))}
            </div>
          </div>
        </section>

        {/* Closing */}
        <section className="relative overflow-hidden border-t border-border/70">
          <BrandMark className="pointer-events-none absolute -right-[6%] top-1/2 hidden aspect-square w-[min(42vw,36rem)] -translate-y-1/2 opacity-[0.07] lg:block" />
          <div className="relative mx-auto max-w-6xl px-5 py-28 sm:px-8 lg:py-40">
            <p className="max-w-3xl text-[clamp(2.25rem,5.2vw,4.25rem)] leading-[1.05] font-semibold tracking-[-0.035em] text-fg">
              Send it once, with everything in it.
            </p>
            <InstallButtons className="mt-10" />
          </div>
        </section>
      </main>

      <SiteFooter />
    </div>
  );
}

function InstallPanel({
  platform,
  logo,
  buttonLogo,
  href,
  steps,
  after,
}: {
  platform: string;
  logo: (className: string) => React.ReactNode;
  buttonLogo: (className: string) => React.ReactNode;
  href: string;
  steps: string[];
  after: string;
}) {
  return (
    <div className="flex flex-col rounded-2xl border border-border bg-raised p-7 sm:p-9">
      <h3 className="flex items-center gap-3.5 text-3xl font-semibold tracking-tight text-fg">
        {logo("size-9 shrink-0")}
        {platform}
      </h3>
      <ol className="mt-8 flex-1 space-y-5">
        {steps.map((step, i) => (
          <li key={step} className="flex gap-4">
            <span className="flex size-7 shrink-0 items-center justify-center rounded-full border border-fg/15 bg-surface text-sm text-fg tabular-nums">
              {i + 1}
            </span>
            <p className="pt-0.5 leading-relaxed text-fg/85">{step}</p>
          </li>
        ))}
      </ol>
      <p className="mt-8 border-t border-border pt-6 text-sm leading-relaxed text-subtle">
        {after}
      </p>
      <a
        href={href}
        className={cn(
          buttonVariants({ variant: "default" }),
          "mt-7 h-11 gap-2.5 self-start rounded-full bg-primary text-primary-foreground pr-5 pl-4 text-[0.95rem] hover:bg-primary/85",
        )}
      >
        {buttonLogo("size-[1.15rem]")}
        Add to {platform}
      </a>
    </div>
  );
}

function PrivacyPoint({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="border-t border-fg/15 pt-5">
      <dt className="text-lg font-medium tracking-tight text-fg">{title}</dt>
      <dd className="mt-2 max-w-lg leading-relaxed text-subtle">{children}</dd>
    </div>
  );
}
