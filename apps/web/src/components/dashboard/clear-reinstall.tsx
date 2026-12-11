"use client";

/**
 * On the "You're connected" page: Remindly is installed again, so the
 * dashboard's sign-in page can go back to offering a normal sign-in.
 */
import { useEffect } from "react";
import { clearReinstall } from "@/lib/dashboard-marker";

export function ClearReinstall({ platform }: { platform?: string }) {
  useEffect(() => {
    clearReinstall(platform === "discord" ? "discord" : "slack");
  }, [platform]);
  return null;
}
