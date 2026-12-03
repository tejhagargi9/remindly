/**
 * Site-wide settings. Install URLs come from env so the OAuth links can be
 * swapped per environment without touching components.
 */
export const site = {
  name: "Remindly",
  tagline: "Remember what matters before you hit send.",
  url: "https://remindly.space",
  dashboardUrl: "https://app.remindly.space",
  contactEmail: "tejhagargi9@gmail.com",
  owner: "Tej Hagargi",
  legalUpdated: "3 December 2026",
  install: {
    discord: process.env.NEXT_PUBLIC_DISCORD_INSTALL_URL ?? "#install",
    slack: process.env.NEXT_PUBLIC_SLACK_INSTALL_URL ?? "#install",
  },
} as const;
