import { faqs } from "@/lib/faq";
import { absoluteUrl } from "@/lib/seo";
import { site } from "@/lib/site";

type Thing = Record<string, unknown>;

/**
 * Renders schema.org structured data. Server component: the JSON is in the
 * initial HTML, which is what Google reads.
 */
export function JsonLd({ data }: { data: Thing | Thing[] }) {
  const graph = Array.isArray(data) ? data : [data];
  const json = JSON.stringify({ "@context": "https://schema.org", "@graph": graph })
    // Prevent "</script>" in content from closing the tag early.
    .replace(/</g, "\\u003c");
  return <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: json }} />;
}

const ORG_ID = `${site.url}/#organization`;
const SITE_ID = `${site.url}/#website`;

export const organizationSchema: Thing = {
  "@type": "Organization",
  "@id": ORG_ID,
  name: site.name,
  url: site.url,
  email: site.contactEmail,
  founder: { "@type": "Person", name: site.owner },
  logo: {
    "@type": "ImageObject",
    url: absoluteUrl("/remindly-icon-512.png"),
    width: 512,
    height: 512,
  },
};

export const websiteSchema: Thing = {
  "@type": "WebSite",
  "@id": SITE_ID,
  name: site.name,
  url: site.url,
  description: site.description,
  inLanguage: "en",
  publisher: { "@id": ORG_ID },
};

export const softwareApplicationSchema: Thing = {
  "@type": "SoftwareApplication",
  "@id": `${site.url}/#app`,
  name: site.name,
  url: site.url,
  description: site.description,
  applicationCategory: "BusinessApplication",
  applicationSubCategory: "Team communication",
  operatingSystem: "Web, Slack, Discord",
  offers: { "@type": "Offer", price: "0", priceCurrency: "USD" },
  publisher: { "@id": ORG_ID },
  featureList: [
    "Checks your Slack or Discord message before you send it",
    "Flags unanswered questions, changed decisions and missing details",
    "Shows the source message for every nudge",
    "Never posts without your click",
  ],
};

export const faqSchema: Thing = {
  "@type": "FAQPage",
  "@id": `${site.url}/#faq`,
  mainEntity: faqs.map((f) => ({
    "@type": "Question",
    name: f.question,
    acceptedAnswer: { "@type": "Answer", text: f.answer },
  })),
};

/** Home > Page breadcrumb for subpages. */
export function breadcrumbSchema(title: string, path: string): Thing {
  return {
    "@type": "BreadcrumbList",
    itemListElement: [
      { "@type": "ListItem", position: 1, name: site.name, item: absoluteUrl("/") },
      { "@type": "ListItem", position: 2, name: title, item: absoluteUrl(path) },
    ],
  };
}
