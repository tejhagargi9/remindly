/**
 * The signed-out page. Slack's own errors come back as ?error= on the landing
 * URL, so each one is said in words here rather than left as a code.
 */
import { DiscordLogo, SlackLogo } from "@/components/site/brand-icons";
import { Button } from "@/components/ui/button";
import { discordSignInUrl, signInUrl } from "@/lib/dashboard-api";
import { needsReinstall } from "@/lib/dashboard-marker";
import { site } from "@/lib/site";

const REASONS: Record<string, string> = {
  not_installed:
    "Remindly isn't installed where you signed in yet. Add it to your workspace or server first.",
  install_cancelled:
    "Remindly wasn't installed, so /remindly won't work in Slack yet.",
  expired: "That sign-in took too long. Try again.",
  cancelled: "Sign-in was cancelled.",
  slack: "Slack couldn't confirm who you are. Try again.",
  discord: "Discord couldn't confirm who you are. Try again.",
};

/** Only rendered after a failed request, so `window` is always there. */
function isLocal(): boolean {
  const host = window.location.hostname;
  return host === "localhost" || host === "127.0.0.1";
}

export function SignIn({
  reason,
  cookieBlocked,
}: {
  reason?: string;
  cookieBlocked?: boolean;
}) {
  const message = reason ? (REASONS[reason] ?? REASONS.slack) : null;
  // After a wipe, install is the only useful next step; signing in would
  // just put the platform's own consent screen in front of it.
  const reinstallSlack = needsReinstall("slack");
  const reinstallDiscord = needsReinstall("discord");
  const reinstall = reinstallSlack || reinstallDiscord;
  const deleted = [
    reinstallSlack ? "Slack workspace" : null,
    reinstallDiscord ? "Discord server" : null,
  ].filter(Boolean);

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
      <p className="mt-1.5 text-sm text-subtle">
        New to Remindly?{" "}
        <a
          href={`${site.url}/how-it-works`}
          className="text-lime-text underline underline-offset-2"
        >
          See how it works
        </a>
        .
      </p>

      {message ? (
        <div
          role="alert"
          className="mt-5 rounded-xl border border-border bg-surface px-4 py-3 text-sm text-fg"
        >
          {message}
          {/* Signing in can't fix this one, so offer the step that does. */}
          {(reason === "not_installed" || reason === "install_cancelled") &&
          !reinstall ? (
            <span className="mt-2 flex gap-4">
              <a className="font-medium underline" href={site.install.slack}>
                Add to Slack
              </a>
              <a className="font-medium underline" href={site.install.discord}>
                Add to Discord
              </a>
            </span>
          ) : null}
        </div>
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
          {isLocal() ? (
            <>
              The dashboard is on <code>localhost</code> while the API answers
              on a tunnel, so the session cookie counts as third-party. Allow
              cross-site cookies for this site — in Brave, click the Shields
              icon and turn Shields off — then sign in again. Production serves
              both from <code>remindly.space</code>, where this doesn&rsquo;t
              arise.
            </>
          ) : (
            <>
              Allow cookies for <code>remindly.space</code> in your browser
              settings, then sign in again.
            </>
          )}
        </div>
      ) : null}

      {reinstall ? (
        <p className="mt-5 rounded-xl border border-border bg-surface px-4 py-3 text-sm leading-relaxed text-fg">
          Remindly&rsquo;s data for your {deleted.join(" and ")} was deleted.
          Install it again to start fresh.
        </p>
      ) : null}
      <Button
        size="lg"
        className="mt-6 w-full"
        render={<a href={reinstallSlack ? site.install.slack : signInUrl} />}
      >
        <SlackLogo aria-hidden className="size-4" />
        {reinstallSlack ? "Install Remindly in Slack" : "Sign in with Slack"}
      </Button>
      {/* Sign in where you installed it: the two are separate workspaces, and
          Remindly has no account linking them. */}
      <Button
        size="lg"
        variant="outline"
        className="mt-2.5 w-full"
        render={
          <a href={reinstallDiscord ? site.install.discord : discordSignInUrl} />
        }
      >
        <DiscordLogo aria-hidden className="size-4" />
        {reinstallDiscord ? "Install Remindly in Discord" : "Sign in with Discord"}
      </Button>

      <p className="mt-4 text-xs leading-relaxed text-subtle">
        Remindly only asks who you are. It never reads your messages to sign you
        in, and signing in doesn&rsquo;t change what the app can see.{" "}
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
