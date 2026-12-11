"use client";

/**
 * On the "You're connected" page: Remindly is installed again, so the
 * dashboard's sign-in page can go back to offering "Sign in with Slack".
 */
import { useEffect } from "react";
import { clearSlackReinstall } from "@/lib/dashboard-marker";

export function ClearReinstall({ platform }: { platform?: string }) {
  useEffect(() => {
    if (platform !== "discord") clearSlackReinstall();
  }, [platform]);
  return null;
}
