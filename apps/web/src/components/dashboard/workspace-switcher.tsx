"use client";

/**
 * Picking which workspace to look at.
 *
 * One session can hold both platforms, so this lists every workspace it can
 * see — Slack workspaces and Discord servers together — and offers to connect
 * whichever platform isn't signed in yet. Connecting the second one keeps the
 * first.
 *
 * Hidden only when there is genuinely nothing to do: one workspace and both
 * platforms already connected.
 */
import { Check, ChevronDown, Plus } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { DiscordLogo, SlackLogo } from "@/components/site/brand-icons";
import { discordSignInUrl, type Workspace } from "@/lib/dashboard-api";
import { needsReinstall } from "@/lib/dashboard-marker";
import { site } from "@/lib/site";

/**
 * Slack always goes to the install link: it's needed the first time and after
 * "Delete everything", and on a workspace that already has Remindly Slack just
 * confirms it. Either way the install signs you in, keeping the other
 * platform. "Sign in with Slack" would only add Slack's "Accept and Continue"
 * screen in front of that.
 *
 * Discord signs in unless this browser deleted its server: adding the bot
 * needs Manage Server, which most members of a server don't have, while
 * signing in works for anyone (and goes on to "Add to server" if none of
 * their servers has Remindly).
 */
function connectOptions() {
  return [
    {
      platform: "slack",
      label: "Connect Slack",
      href: site.install.slack,
      Logo: SlackLogo,
    },
    {
      platform: "discord",
      label: "Connect Discord",
      href: needsReinstall("discord") ? site.install.discord : discordSignInUrl,
      Logo: DiscordLogo,
    },
  ];
}

export function WorkspaceSwitcher({
  workspaces,
  current,
  platforms,
  onPick,
}: {
  workspaces: Workspace[];
  current: string;
  platforms: string[];
  onPick: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    const escape = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  const missing = connectOptions().filter((c) => !platforms.includes(c.platform));
  if (workspaces.length < 2 && missing.length === 0) return null;
  const here = workspaces.find((w) => w.id === current);

  return (
    <div ref={box} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="listbox"
        aria-expanded={open}
        className="flex items-center gap-1.5 rounded-lg border border-border bg-canvas px-2.5 py-1.5 text-sm text-fg hover:bg-raised"
      >
        <span className="max-w-[12rem] truncate">
          {here?.name ?? "Workspace"}
        </span>
        <ChevronDown aria-hidden className="size-3.5 text-subtle" />
      </button>

      {open ? (
        <ul
          role="listbox"
          aria-label="Workspace"
          className="absolute right-0 z-30 mt-1.5 max-h-72 w-60 overflow-auto rounded-xl border border-border bg-canvas p-1 shadow-lg"
        >
          {workspaces.map((w) => (
            <li key={w.id}>
              <button
                type="button"
                role="option"
                aria-selected={w.id === current}
                onClick={() => {
                  setOpen(false);
                  if (w.id !== current) onPick(w.id);
                }}
                className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-sm text-fg hover:bg-raised"
              >
                <Check
                  aria-hidden
                  className={`size-3.5 shrink-0 ${w.id === current ? "text-lime-text" : "invisible"}`}
                />
                <span className="truncate">{w.name}</span>
                <span className="ml-auto shrink-0 text-xs capitalize text-subtle">
                  {w.platform}
                </span>
              </button>
            </li>
          ))}
          {missing.length > 0 ? (
            <>
              <li role="presentation" className="my-1 border-t border-border" />
              {missing.map(({ label, href, Logo }) => (
                <li key={href} role="presentation">
                  {/* A link, not an option: it leaves to sign in, and comes
                      back with this session widened rather than replaced. */}
                  <a
                    href={href}
                    className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-sm text-fg hover:bg-raised"
                  >
                    <Plus
                      aria-hidden
                      className="size-3.5 shrink-0 text-subtle"
                    />
                    <Logo aria-hidden className="size-3.5 shrink-0" />
                    <span className="truncate">{label}</span>
                  </a>
                </li>
              ))}
            </>
          ) : null}
        </ul>
      ) : null}
    </div>
  );
}
