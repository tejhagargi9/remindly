import type { Metadata } from "next";
import { LegalPage } from "@/components/site/legal-page";
import { pageMetadata } from "@/lib/seo";
import { site } from "@/lib/site";

export const metadata: Metadata = pageMetadata({
  title: "Terms of service",
  path: "/terms",
  description:
    "Terms of service for Remindly, the AI app for Slack and Discord that checks your message for missing context before you send it.",
});

const toc = [
  { id: "agreement", label: "The agreement" },
  { id: "using-remindly", label: "Using Remindly" },
  { id: "your-content", label: "Your content" },
  { id: "acceptable-use", label: "Acceptable use" },
  { id: "ai-output", label: "AI output" },
  { id: "third-party", label: "Discord and Slack" },
  { id: "fees", label: "Fees" },
  { id: "ending", label: "Ending the agreement" },
  { id: "disclaimers", label: "Disclaimers" },
  { id: "liability", label: "Limitation of liability" },
  { id: "changes", label: "Changes" },
  { id: "contact", label: "Contact" },
];

export default function TermsPage() {
  return (
    <LegalPage
      path="/terms"
      title="Terms of service"
      toc={toc}
      intro={
        <p>
          The rules for installing and using Remindly. They&apos;re written to be read, so please
          read them.
        </p>
      }
    >
      <h2 id="agreement">The agreement</h2>
      <p>
        These terms are an agreement between you and {site.owner}, who operates Remindly. By
        installing Remindly in a Discord server or Slack workspace, or by using it, you agree to
        them. If you install Remindly for an organisation, you confirm you&apos;re allowed to
        agree on its behalf.
      </p>

      <h2 id="using-remindly">Using Remindly</h2>
      <p>
        Remindly is an app that remembers your team&apos;s conversations and, when you run
        /remindly, points out context your message may be missing. You need a Discord or Slack
        account and permission from your server or workspace admin to use it.
      </p>
      <p>You&apos;re responsible for activity under your account and for keeping it secure.</p>

      <h2 id="your-content">Your content</h2>
      <p>
        Your messages and data stay yours. You give us permission to process them only as needed
        to run Remindly for you, as described in our <a href="/privacy">privacy policy</a>. Admins
        are responsible for making sure their team knows Remindly is installed and what it reads.
      </p>

      <h2 id="acceptable-use">Acceptable use</h2>
      <p>Don&apos;t use Remindly to:</p>
      <ul>
        <li>break the law or the rules of Discord or Slack;</li>
        <li>read conversations you or your organisation aren&apos;t allowed to access;</li>
        <li>harass, surveil or profile people;</li>
        <li>probe, overload or reverse engineer the service, or get around its limits.</li>
      </ul>
      <p>We may suspend access that breaks these rules.</p>

      <h2 id="ai-output">AI output</h2>
      <p>
        Nudges are produced by AI and can be wrong or incomplete. Each one links to the message it
        came from so you can check it. You decide what to add and send, and you&apos;re
        responsible for the messages you post. Remindly never posts without your click.
      </p>

      <h2 id="third-party">Discord and Slack</h2>
      <p>
        Remindly works through Discord and Slack, which have their own terms. We&apos;re not
        responsible for their services, and changes they make may affect how Remindly works.
      </p>

      <h2 id="fees">Fees</h2>
      <p>
        Remindly is currently free. If we introduce paid plans, we&apos;ll tell admins in advance,
        and nothing will be charged without your agreement.
      </p>

      <h2 id="ending">Ending the agreement</h2>
      <p>
        You can stop at any time by removing Remindly from your server or workspace. We may stop
        offering Remindly, or end your access, with reasonable notice, or straight away if these
        terms are broken. When access ends, we delete your data as described in the privacy
        policy.
      </p>

      <h2 id="disclaimers">Disclaimers</h2>
      <p>
        Remindly is provided &ldquo;as is&rdquo;. To the extent the law allows, we don&apos;t
        promise it will be uninterrupted, error-free or catch everything your message is missing.
      </p>

      <h2 id="liability">Limitation of liability</h2>
      <p>
        To the extent the law allows, we&apos;re not liable for indirect or consequential losses,
        or for lost profits or data. Our total liability for any claim is limited to the amount
        you paid us in the 12 months before it, or USD 100 if you paid nothing.
      </p>

      <h2 id="changes">Changes</h2>
      <p>
        We may update these terms. If a change matters, we&apos;ll update the date at the top and
        let admins know before it takes effect. Continuing to use Remindly means you accept the
        updated terms.
      </p>

      <h2 id="contact">Contact</h2>
      <p>
        Questions about these terms:{" "}
        <a href={`mailto:${site.contactEmail}`}>{site.contactEmail}</a>.
      </p>
    </LegalPage>
  );
}
