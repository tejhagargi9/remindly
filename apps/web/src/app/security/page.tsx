import type { Metadata } from "next";
import { LegalPage } from "@/components/site/legal-page";
import { pageMetadata } from "@/lib/seo";
import { site } from "@/lib/site";

export const metadata: Metadata = pageMetadata({
  title: "Security and data",
  path: "/security",
  description:
    "How Remindly handles your data in Slack and Discord: what it reads, what it stores, what it deletes, and every permission it asks for.",
});

const toc = [
  { id: "at-a-glance", label: "At a glance" },
  { id: "read", label: "What Remindly reads" },
  { id: "stored", label: "What it stores" },
  { id: "deleted", label: "What it deletes" },
  { id: "permissions", label: "Permissions it asks for" },
  { id: "protection", label: "How data is protected" },
  { id: "ai", label: "AI and your data" },
  { id: "report", label: "Report a problem" },
];

export default function SecurityPage() {
  return (
    <LegalPage
      path="/security"
      title="Security and data"
      toc={toc}
      intro={
        <p>
          A plain-language account of what Remindly reads, what it keeps, and what it throws away.
          For the formal version, see the <a className="underline underline-offset-3" href="/privacy">privacy policy</a>.
        </p>
      }
    >
      <h2 id="at-a-glance">At a glance</h2>
      <table>
        <thead>
          <tr>
            <th scope="col"></th>
            <th scope="col">Discord</th>
            <th scope="col">Slack</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <th scope="row">Reads</th>
            <td>Channels an admin allows</td>
            <td>Only what you can already see, at check time</td>
          </tr>
          <tr>
            <th scope="row">Stores messages</th>
            <td>Yes, as searchable memory</td>
            <td>No</td>
          </tr>
          <tr>
            <th scope="row">Stores your draft</th>
            <td>No</td>
            <td>No</td>
          </tr>
          <tr>
            <th scope="row">Posts for you</th>
            <td>Only when you click</td>
            <td>Only when you click Send</td>
          </tr>
        </tbody>
      </table>

      <h2 id="read">What Remindly reads</h2>
      <p>
        <strong>On Discord</strong>, Remindly reads message history and new messages in the
        channels your admin allows, and nothing else. It needs Discord&apos;s Message Content
        permission to do this.
      </p>
      <p>
        <strong>On Slack</strong>, Remindly reads nothing in the background. When you run
        /remindly, it searches Slack live, with your own access, so it can only see what you can
        already see.
      </p>
      <p>
        Remindly only checks a message when you run /remindly. It doesn&apos;t watch what you type.
      </p>

      <h2 id="stored">What it stores</h2>
      <ul>
        <li>
          <strong>Discord memory:</strong> messages from allowed channels, plus short facts and
          search indexes made from them, each linked to its source message.
        </li>
        <li>
          <strong>Access tokens</strong> from Discord and Slack, encrypted.
        </li>
        <li>
          <strong>IDs and names</strong> for servers, workspaces, channels and people, so a nudge
          can say who said what.
        </li>
        <li>
          <strong>Operational logs</strong> such as timings and errors, without message text, kept
          for up to 90 days.
        </li>
      </ul>

      <h2 id="deleted">What it deletes</h2>
      <ul>
        <li>Delete a Discord message and its memory is deleted too. Edit it and the memory updates.</li>
        <li>Remove a channel from the allowed list and its memory is deleted.</li>
        <li>Uninstall Remindly, or wipe data from the dashboard, and everything for your organisation is deleted within 30 days.</li>
        <li>Slack messages and the drafts you check are never kept, so there&apos;s nothing to delete.</li>
      </ul>

      <h2 id="permissions">Permissions it asks for</h2>
      <h3>Discord</h3>
      <ul>
        <li><strong>View Channels</strong> and <strong>Read Message History</strong>: to build memory from allowed channels.</li>
        <li><strong>Send Messages</strong>: to reply to /remindly privately and post when you click.</li>
        <li><strong>Message Content</strong>: to read the text of messages, not just that they exist.</li>
        <li><strong>Manage Webhooks</strong>: only if your admin turns on posting through Remindly.</li>
      </ul>
      <h3>Slack</h3>
      <ul>
        <li><strong>Commands</strong>: so you can run /remindly.</li>
        <li><strong>Post messages</strong>: as the app, and as you after you connect your account.</li>
        <li><strong>Search</strong>: as you, so checks only use messages you can already see.</li>
      </ul>

      <h2 id="protection">How data is protected</h2>
      <ul>
        <li>All traffic is encrypted with HTTPS.</li>
        <li>Access tokens are encrypted at rest with a separate key.</li>
        <li>Each organisation&apos;s data is kept separate, and every lookup is scoped to it.</li>
        <li>Secrets and keys for running Remindly are kept out of the code and limited to the services that need them.</li>
      </ul>

      <h2 id="ai">AI and your data</h2>
      <p>
        Before any text reaches an AI model, Remindly removes secrets like API keys, tokens and
        passwords. Your data is never used to train models, ours or anyone else&apos;s.
      </p>

      <h2 id="report">Report a problem</h2>
      <p>
        Found a security issue? Email <a href={`mailto:${site.contactEmail}`}>{site.contactEmail}</a>{" "}
        with the details. We&apos;ll reply as soon as we can and keep you updated while we fix it.
        Please don&apos;t access other people&apos;s data while testing.
      </p>
    </LegalPage>
  );
}
