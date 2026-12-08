/**
 * Site-wide settings.
 *
 * The install links point at the API, which owns the OAuth flow and the
 * scopes. They are derived from one API URL rather than set per button, so
 * they can't be half-configured: a missing NEXT_PUBLIC_SLACK_INSTALL_URL used
 * to leave "Add to Slack" pointing at "#install", a dead anchor.
 */
const apiUrl = (
  process.env.NEXT_PUBLIC_API_URL ?? "https://api.remindly.space"
).replace(/\/$/, "");
export const site = {
  name: "Remindly",
  tagline: "Catch what you forgot before you hit send.",
  /** Home page <title>: brand + main keywords, under 60 characters. */
  defaultTitle: "Remindly: AI check before you send in Slack & Discord",
  /** Home page meta description: under 160 characters. */
  description:
    "Run /remindly before you post in Slack or Discord. It catches what your message is missing, like an unanswered question or a changed decision, with proof.",
  url: "https://remindly.space",
  /**
   * The dashboard. Its own host in production; locally it shares this origin
   * at /app, because there is no app.localhost to point a browser at.
   */
  dashboardUrl: process.env.NEXT_PUBLIC_DASHBOARD_URL ?? "https://app.remindly.space",
  contactEmail: "tejhagargi9@gmail.com",
  owner: "Tej Hagargi",
  legalUpdated: "3 December 2026",
  /** Both add the app; Slack's link also connects the person who clicks it. */
  install: {
    discord: `${apiUrl}/install/discord`,
    slack: `${apiUrl}/install/slack`,
  },
} as const;
