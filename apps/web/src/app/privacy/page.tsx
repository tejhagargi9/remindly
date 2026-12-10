import type { Metadata } from "next";
import { LegalPage } from "@/components/site/legal-page";
import { pageMetadata } from "@/lib/seo";
import { site } from "@/lib/site";

export const metadata: Metadata = pageMetadata({
  title: "Privacy policy",
  path: "/privacy",
  description:
    "Remindly privacy policy: what the Slack and Discord app collects, how AI processes it, how long it is kept, and how to delete your data.",
});

const toc = [
  { id: "who-we-are", label: "Who we are" },
  { id: "what-we-collect", label: "What we collect" },
  { id: "how-we-use-it", label: "How we use it" },
  { id: "ai-processing", label: "AI processing" },
  { id: "sharing", label: "Who we share it with" },
  { id: "retention", label: "How long we keep it" },
  { id: "your-choices", label: "Your choices and rights" },
  { id: "security", label: "Security" },
  { id: "children", label: "Children" },
  { id: "changes", label: "Changes" },
  { id: "contact", label: "Contact" },
];

export default function PrivacyPage() {
  return (
    <LegalPage
      path="/privacy"
      title="Privacy policy"
      toc={toc}
      intro={
        <p>
          Remindly reads your team&apos;s conversations so it can remind you of what matters. This
          page explains exactly what that means for your data on Discord and Slack.
        </p>
      }
    >
      <h2 id="who-we-are">Who we are</h2>
      <p>
        Remindly (&ldquo;Remindly&rdquo;, &ldquo;we&rdquo;, &ldquo;us&rdquo;) is operated by {site.owner}.
        It is an app for Discord and Slack, available at{" "}
        <a href={site.url}>remindly.space</a>. If you have a question about this policy, email{" "}
        <a href={`mailto:${site.contactEmail}`}>{site.contactEmail}</a>.
      </p>
      <p>
        When a workspace or server installs Remindly, the organisation that installs it decides
        what Remindly may access. We process their members&apos; messages on that
        organisation&apos;s behalf.
      </p>

      <h2 id="what-we-collect">What we collect</h2>
      <h3>From Discord</h3>
      <ul>
        <li>
          <strong>Messages in channels the admin allows.</strong> Remindly reads message history
          and new messages in those channels only, including the author, channel and time.
        </li>
        <li>
          <strong>Memory built from those messages.</strong> We turn messages into short facts
          (for example &ldquo;PR #412 needs migration 0087&rdquo;) and search indexes, linked back
          to the original message.
        </li>
        <li>
          <strong>Server details.</strong> Server, channel and user IDs, and display names, so
          nudges can say who said what and where.
        </li>
        <li>
          <strong>Edits and deletions.</strong> When a message is edited, we update its memory.
          When it is deleted, we delete its memory.
        </li>
      </ul>
      <h3>From Slack</h3>
      <ul>
        <li>
          <strong>Nothing from your messages is stored.</strong> When you run /remindly, we use
          Slack&apos;s search to look at messages you can already see, live, for that check only.
        </li>
        <li>
          <strong>Access tokens.</strong> When your workspace installs Remindly, and when you
          connect your own account, Slack gives us tokens. We store them encrypted so Remindly
          can search on your behalf and post your message when you click Send.
        </li>
        <li>
          <strong>Workspace details.</strong> Workspace, channel and user IDs needed to run the
          app.
        </li>
      </ul>
      <h3>From everyone</h3>
      <ul>
        <li>
          <strong>The message you check.</strong> The draft you pass to /remindly is processed
          for that check and not stored.
        </li>
        <li>
          <strong>Dashboard account details.</strong> Your name and platform account ID when you
          sign in to the dashboard.
        </li>
        <li>
          <strong>Usage and error data.</strong> When checks run, how long they take, and errors,
          so we can keep Remindly working. These records don&apos;t include message text.
        </li>
      </ul>

      <h2 id="how-we-use-it">How we use it</h2>
      <ul>
        <li>To find missing context when you run /remindly and show you where it came from.</li>
        <li>To post your message when you click Send or Post.</li>
        <li>To show admins what Remindly is connected to, and let them change or remove it.</li>
        <li>To fix problems, prevent abuse and measure whether nudges are accurate.</li>
      </ul>
      <p>We don&apos;t sell your data, use it for advertising, or build profiles of people.</p>

      <h2 id="ai-processing">AI processing</h2>
      <p>
        Remindly uses AI models to understand messages and decide whether something important is
        missing. Before any text reaches a model, we remove secrets such as API keys, tokens and
        passwords.
      </p>
      <p>
        <strong>Your data is never used to train AI models</strong>, by us or by the model
        providers we use. Those providers process text only to return a result to us.
      </p>

      <h2 id="sharing">Who we share it with</h2>
      <p>
        We share data only with service providers that help us run Remindly, under contracts that
        limit how they use it:
      </p>
      <ul>
        <li>Cloud hosting and database providers, to store and run the service.</li>
        <li>AI model providers, to process text for checks, as described above.</li>
        <li>Error monitoring and AI quality tools, to find bugs and measure accuracy.</li>
      </ul>
      <p>
        We may also disclose data if the law requires it, or to protect the safety of our users.
        If Remindly is ever sold or merged, this policy will continue to apply to your data.
      </p>

      <h2 id="retention">How long we keep it</h2>
      <ul>
        <li>
          <strong>Discord memory</strong> is kept while Remindly is installed and the channel is
          allowed. Removing a channel, removing Remindly, or wiping data from the dashboard deletes
          it within 30 days.
        </li>
        <li>
          <strong>Slack message content</strong> is never stored.
        </li>
        <li>
          <strong>Access tokens</strong> are deleted when Remindly is uninstalled or you
          disconnect your account.
        </li>
        <li>
          <strong>Usage and error logs</strong> are kept for up to 90 days.
        </li>
      </ul>

      <h2 id="your-choices">Your choices and rights</h2>
      <ul>
        <li>Admins can choose which Discord channels Remindly reads, at any time.</li>
        <li>Admins can wipe all of their organisation&apos;s data from the dashboard.</li>
        <li>Anyone can disconnect their Slack account from Remindly.</li>
        <li>
          You can ask us for a copy of your data, to correct it, or to delete it, by emailing{" "}
          <a href={`mailto:${site.contactEmail}`}>{site.contactEmail}</a>. Depending on where you
          live, you may have further rights under laws such as the GDPR or India&apos;s DPDP Act.
        </li>
      </ul>
      <p>
        If your organisation installed Remindly, we may refer some requests to your admin, since
        they control your organisation&apos;s data.
      </p>

      <h2 id="security">Security</h2>
      <p>
        Data is encrypted in transit and access tokens are encrypted at rest. Read more on our{" "}
        <a href="/security">security page</a>.
      </p>

      <h2 id="children">Children</h2>
      <p>
        Remindly is built for teams at work and is not meant for anyone under 16. We don&apos;t
        knowingly collect data from children.
      </p>

      <h2 id="changes">Changes to this policy</h2>
      <p>
        If we change this policy in a way that matters, we&apos;ll update the date at the top and
        let admins know before the change takes effect.
      </p>

      <h2 id="contact">Contact</h2>
      <p>
        Questions or requests: <a href={`mailto:${site.contactEmail}`}>{site.contactEmail}</a>.
      </p>
    </LegalPage>
  );
}
