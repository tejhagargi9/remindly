/**
 * Landing page FAQ. The same data renders the visible FAQ section and the
 * FAQPage JSON-LD: Google requires structured data to match what's on the page.
 */
export const faqs: { question: string; answer: string }[] = [
  {
    question: "What does Remindly do?",
    answer:
      "Remindly checks your message before you post it in Slack or Discord. Run /remindly with your draft and it points out what's missing, like an unanswered question, a decision that changed, or a detail your team always asks for. Each nudge shows the message it came from.",
  },
  {
    question: "Does Remindly read my messages while I type?",
    answer:
      "No. Nothing runs until you type /remindly. Remindly never watches your drafts, and the message you check is not stored.",
  },
  {
    question: "What does Remindly store from Slack?",
    answer:
      "Nothing from your messages. When you run /remindly, it searches Slack live with your own access, so it only sees what you can already see, and forgets it after the check.",
  },
  {
    question: "Which Discord channels does Remindly read?",
    answer:
      "Only the channels a server admin allows. If a message is edited, Remindly updates its memory. If a message is deleted, its memory is deleted too.",
  },
  {
    question: "Will Remindly post messages for me?",
    answer:
      "Only when you click Send. You choose which nudges to add, and nothing goes out on its own.",
  },
  {
    question: "Does Remindly fix grammar or tone?",
    answer:
      "No. Remindly only flags context your message is missing. It leaves your writing alone.",
  },
  {
    question: "Is my data used to train AI models?",
    answer:
      "No. Your data is never used to train any model. Secrets like API keys and passwords are removed before text reaches an AI model, and admins can wipe all data from the dashboard.",
  },
  {
    question: "How much does Remindly cost?",
    answer: "Remindly is free right now. If paid plans arrive, admins will be told in advance.",
  },
];
