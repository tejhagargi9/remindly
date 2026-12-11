"use client";

/**
 * Deleting everything Remindly holds for the workspace.
 *
 * The privacy page promises an admin can do this, so it is here and it is
 * real. It is also irreversible and silent afterwards, so it asks for the
 * workspace's name to be typed rather than a yes: a confirm dialog is cleared
 * by the same reflex that opened it.
 */
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { ApiError, SignedOut, wipeWorkspace } from "@/lib/dashboard-api";
import { markReinstall } from "@/lib/dashboard-marker";
import { site } from "@/lib/site";

export function DangerZone({
  workspace,
  workspaceId,
  platform,
}: {
  workspace: string;
  workspaceId: string;
  platform: string;
}) {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const matches = typed.trim().toLowerCase() === workspace.trim().toLowerCase();

  async function wipe() {
    setBusy(true);
    setError(null);
    try {
      await wipeWorkspace(workspaceId);
      if (platform === "slack" || platform === "discord") {
        // The install went with the data, but the app is still in Slack or
        // the server, so signing in now only finds "not installed". Go
        // straight to the install page instead, which records it from
        // scratch (and signs you back in). Remembered, so coming back
        // without finishing still offers install rather than sign-in.
        markReinstall(platform);
        window.location.assign(site.install[platform]);
        return;
      }
      // Everyone is signed out, this tab included, so start again from the top.
      window.location.reload();
    } catch (e) {
      setBusy(false);
      setError(
        e instanceof SignedOut
          ? "Your session ended. Sign in again."
          : e instanceof ApiError
            ? e.message
            : "Something went wrong.",
      );
    }
  }

  return (
    <section className="rounded-2xl border border-destructive/25 bg-canvas p-5 sm:p-6">
      <h2 className="text-[0.95rem] font-semibold text-fg">
        Delete everything
      </h2>
      <p className="mt-1.5 max-w-prose text-sm leading-relaxed text-subtle">
        Removes every check, nudge and connected account Remindly holds for{" "}
        <strong className="font-medium text-fg">{workspace}</strong>, and signs
        everyone out. This can&rsquo;t be undone, and{" "}
        <code className="text-fg">/remindly</code> stops working until someone
        installs Remindly again.
        {platform === "slack"
          ? " Afterwards you'll go straight to Slack to install it fresh."
          : platform === "discord"
            ? " Afterwards you'll go straight to Discord to add it to the server fresh."
            : null}
      </p>

      {open ? (
        <div className="mt-4 max-w-sm">
          <label htmlFor="confirm-wipe" className="text-xs font-medium text-fg">
            Type <span className="font-semibold">{workspace}</span> to confirm
          </label>
          <input
            id="confirm-wipe"
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            autoComplete="off"
            className="mt-1.5 w-full rounded-lg border border-input bg-canvas px-3 py-2 text-sm text-fg outline-none focus-visible:border-destructive"
          />
          <div className="mt-3 flex items-center gap-2">
            <Button
              variant="destructive"
              disabled={!matches || busy}
              onClick={wipe}
            >
              {busy ? "Deleting…" : "Delete everything"}
            </Button>
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() => {
                setOpen(false);
                setTyped("");
                setError(null);
              }}
            >
              Cancel
            </Button>
          </div>
          {error ? (
            <p role="alert" className="mt-2 text-xs text-destructive">
              {error}
            </p>
          ) : null}
        </div>
      ) : (
        <Button
          variant="destructive"
          className="mt-4"
          onClick={() => setOpen(true)}
        >
          Delete everything
        </Button>
      )}
    </section>
  );
}
