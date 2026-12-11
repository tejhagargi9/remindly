import type { Metadata } from "next";
import Link from "next/link";
import { LegalPage } from "@/components/site/legal-page";
import { site } from "@/lib/site";
import { pageMetadata } from "@/lib/seo";

export const metadata: Metadata = pageMetadata({
  title: "How Remindly works",
  path: "/how-it-works",
  description:
    "A plain walkthrough of /remindly in Slack and Discord: what an admin does once, what changes for everyone else, and why a check might come back empty.",
});

const toc = [
  { id: "overview", label: "The short version" },
  { id: "slack", label: "Using it in Slack" },
  { id: "discord", label: "Using it in Discord" },
  { id: "not-working", label: "If it looks like it's not working" },
  { id: "reset", label: "What “Delete everything” resets" },
];

export default function HowItWorksPage() {
  return (
    <LegalPage
      path="/how-it-works"
      title="How Remindly works"
      toc={toc}
      intro={
        <p>
          One command, run right before you post: <code>/remindly</code>. It checks your draft
          against what your team already decided, promised, or asked, and tells you — privately —
          if something&rsquo;s missing, with a link to where that came from.
        </p>
      }
    >
      <h2 id="overview">The short version</h2>
      <p>
        An admin adds Remindly to the workspace or server once. After that, anyone on the team can
        run <code>/remindly</code>. Slack and Discord work a little differently, so pick the one
        you&rsquo;re using below.
      </p>

      <h2 id="slack">Using it in Slack</h2>
      <ol>
        <li>
          An admin clicks{" "}
          <a href={site.install.slack}>Add to Slack</a> and then <strong>Allow</strong>.
        </li>
        <li>That&rsquo;s it for setup. There are no channels to pick.</li>
        <li>
          Anyone can run <code>/remindly</code>. The first time each person does, Slack privately
          asks them to connect their account — one click. After that it works for them every time.
        </li>
      </ol>
      <p>
        Slack is searched live, at the moment you run the check, using your own permissions.
        Remindly never stores your Slack messages.
      </p>

      <h2 id="discord">Using it in Discord</h2>
      <ol>
        <li>
          An admin clicks <a href={site.install.discord}>Add to Discord</a> and then{" "}
          <strong>Authorize</strong>.
        </li>
        <li>
          An admin runs <code>/remindly-setup</code> and picks which channels Remindly should
          read. This is the one step that&rsquo;s easy to miss — without it, Remindly has nothing
          stored to check against.
        </li>
        <li>
          Remindly reads those channels&rsquo; recent history in the background (usually under a
          minute). After that, anyone in the server can run <code>/remindly</code>.
        </li>
      </ol>
      <p>
        Edit a message and its memory updates with it; delete one and the memory goes too. Admins
        can change the allowed channels at any time from <code>/remindly-setup</code>.
      </p>

      <h2 id="not-working">If it looks like it&rsquo;s not working</h2>
      <table>
        <thead>
          <tr>
            <th>What you see</th>
            <th>What it means</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>
              <code>/remindly</code> doesn&rsquo;t show up at all
            </td>
            <td>
              Remindly isn&rsquo;t added here yet — an admin needs to{" "}
              <Link href="/#install">install it</Link>.
            </td>
          </tr>
          <tr>
            <td>In Discord, it always says &ldquo;nothing to check&rdquo;</td>
            <td>
              No channels have been chosen yet. An admin needs to run{" "}
              <code>/remindly-setup</code>.
            </td>
          </tr>
          <tr>
            <td>In Slack, it asks you to connect your account</td>
            <td>Normal, and one-time. Click through once and it won&rsquo;t ask again.</td>
          </tr>
          <tr>
            <td>It used to work, now it says &ldquo;not installed&rdquo;</td>
            <td>
              An admin deleted Remindly&rsquo;s data for that workspace or server — see below.
            </td>
          </tr>
        </tbody>
      </table>

      <h2 id="reset">What &ldquo;Delete everything&rdquo; resets</h2>
      <p>
        From the dashboard, an admin can permanently erase everything Remindly holds for one
        workspace or server: every connected account, every stored memory, every check. It never
        touches the other platform, and it never touches your actual Slack or Discord messages —
        only Remindly&rsquo;s own copy. Afterward, that one workspace or server is back to the
        start of its setup above.
      </p>
    </LegalPage>
  );
}
