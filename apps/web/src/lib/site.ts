/**
 * Site-wide settings. Install URLs come from env so the OAuth links can be
 * swapped per environment without touching components.
 */
export const site = {
  name: "Remindly",
  tagline: "Catch what you forgot before you hit send.",
  /** Home page <title>: brand + main keywords, under 60 characters. */
  defaultTitle: "Remindly: AI check before you send in Slack & Discord",
  /** Home page meta description: under 160 characters. */
  description:
    "Run /remindly before you post in Slack or Discord. It catches what your message is missing, like an unanswered question or a changed decision, with proof.",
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
