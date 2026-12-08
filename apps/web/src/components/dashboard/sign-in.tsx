/**
 * The signed-out page. Slack's own errors come back as ?error= on the landing
 * URL, so each one is said in words here rather than left as a code.
 */
import { SlackLogo } from "@/components/site/brand-icons";
import { Button } from "@/components/ui/button";
import { signInUrl } from "@/lib/dashboard-api";
import { site } from "@/lib/site";

const REASONS: Record<string, string> = {
  not_installed:
    "Remindly isn't installed in that Slack workspace yet. Install it first, then sign in.",
  expired: "That sign-in took too long. Try again.",
  cancelled: "Sign-in was cancelled.",
  slack: "Slack couldn't confirm who you are. Try again.",
};

export function SignIn({
  reason,
  cookieBlocked,
}: {
  reason?: string;
  cookieBlocked?: boolean;
}) {
  const message = reason ? (REASONS[reason] ?? REASONS.slack) : null;

  return (
    <main
      id="main"
      className="mx-auto flex min-h-[70vh] max-w-md flex-col justify-center px-5 py-16"
    >
      <h1 className="text-2xl font-semibold tracking-tight text-fg">
        Your dashboard
      </h1>
      <p className="mt-2 text-[0.95rem] leading-relaxed text-subtle">
        See how often Remindly caught something, and which nudges your team
        actually takes.
      </p>

      {message ? (
        <p
          role="alert"
          className="mt-5 rounded-xl border border-border bg-surface px-4 py-3 text-sm text-fg"
        >
          {message}
        </p>
      ) : null}

      {/* Slack said who you are and the session exists; the cookie just never
          came back. Without this the screen is identical to never having
          signed in, which sends people round the same loop. */}
      {cookieBlocked ? (
        <div
          role="alert"
          className="mt-5 rounded-xl border border-border bg-surface px-4 py-3 text-sm leading-relaxed text-fg"
        >
          <strong className="font-medium">
            You signed in, but your browser blocked the cookie.
          </strong>{" "}
          The dashboard is on <code>localhost</code> while the API answers on a
          tunnel, so the session cookie counts as third-party. Allow cross-site
          cookies for this site — in Brave, click the Shields icon and turn
          Shields off — then sign in again. Production serves both from{" "}
          <code>remindly.space</code>, where this doesn&rsquo;t arise.
        </div>
      ) : null}

      <Button size="lg" className="mt-6 w-full" render={<a href={signInUrl} />}>
        <SlackLogo aria-hidden className="size-4" />
        Sign in with Slack
      </Button>

      <p className="mt-4 text-xs leading-relaxed text-subtle">
        Remindly only asks Slack who you are. It never reads your messages to
        sign you in, and signing in doesn&rsquo;t change what the app can see.{" "}
        <a
          href={`${site.url}/privacy`}
          className="text-lime-text underline underline-offset-2"
        >
          Privacy
        </a>
      </p>
    </main>
  );
}
