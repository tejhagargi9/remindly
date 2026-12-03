# Remindly

**Remember what matters before you hit send.**

Remindly is an AI teammate for **Discord** and **Slack**. It remembers what your team said: PRs, decisions, requirements, promises and open questions. When you're about to post a message, run `/remindly` and it tells you what you're missing, with the message it came from.

```
/remindly PR #412 is up for review, retry logic for payments

⚠ PR #412 needs the orders DB migration before deploy. (Ravi in #db-changes, 14 Oct)   [Add]
⚠ Amit asked yesterday when this goes live. Add an ETA?                                 [Add]
                                                                         [Cancel] [Send]
```

- It only checks when you ask.
- It stays quiet unless something important is missing and it has proof.
- No grammar or tone fixes. It only flags missing context.
- It never posts without your click.

🌐 [remindly.space](https://remindly.space) · Dashboard: `app.remindly.space` · API: `api.remindly.space`

---

## Platforms

| Platform | How you use it | Memory | Status |
|---|---|---|---|
| **Discord** | Type `/remindly message: <your text>` in the chat box (or `/remindly` alone for a popup), then get a private reply with nudges and Add / Copy / Post buttons | Stored: bot reads channel history (Message Content intent), honours edits and deletes | 🟢 V0.1 |
| **Slack** | `/remindly` or shortcut opens a modal with nudges, Add and Send (posts as you) | Live: Slack's Real-time Search API at check time. **Nothing from Slack is stored.** | 🟡 V0.5 |
| GitHub | Extra memory source (PRs, reviews) | Stored | Later |
| Teams, Outlook, Telegram, Google Chat, Mattermost, WhatsApp | — | — | Later |

Both APIs are free to use.

## How it works

```
Discord bot ─► ingest ─► workers (threads → facts → embeddings) ─► Postgres + pgvector ─┐
                                                                                         ├─► Check engine ─► nudges
Slack app ──────────────────────────────► Real-time Search API (live, per user) ─────────┘
```

**Check engine:** skip casual messages → classify message type → find entities (PRs, services, people) → retrieve evidence → rule checks → LLM judge → keep the top 3 nudges that have evidence and high confidence.

Full design, data model, week-by-week plan and costs: [`docs/PLAN.md`](docs/PLAN.md)

## Tech stack

FastAPI · Slack Bolt for Python · discord.py · arq + Redis · PostgreSQL 16 + pgvector · LiteLLM · Next.js 15 + Tailwind + shadcn/ui · Railway/Render · Vercel · Langfuse · Sentry · Diffscore (evals)

## Repository layout

```
apps/
  api/            FastAPI, Slack Bolt app, check engine, dashboard API
  worker/         backfill, threading, fact extraction, embeddings, supersede, checklist mining
  discord_bot/    gateway ingest, /remindly command, modals, buttons
  dashboard/      Next.js web app
packages/prompts/ versioned prompts (classify, extract, judge)
evals/            golden datasets + Diffscore configs
infra/            docker-compose, Dockerfiles, Alembic migrations
slack-manifest.yml
```

## Local setup

**You need:** Docker, Python 3.12, Node 20+, pnpm, one LLM API key, a test Discord server, and a free test Slack workspace.

```bash
git clone https://github.com/<you>/remindly.git && cd remindly
cp .env.example .env
docker compose -f infra/docker-compose.yml up -d        # Postgres (pgvector) + Redis

cd apps/api && python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]" && alembic upgrade head
uvicorn remindly_api.main:app --reload --port 8000     # API + Slack (Socket Mode)

cd ../worker && arq remindly_worker.WorkerSettings      # new terminal
cd ../discord_bot && python -m remindly_discord          # new terminal
cd ../dashboard && pnpm install && pnpm dev              # http://localhost:3000
```

### Discord app

1. In the [Discord Developer Portal](https://discord.com/developers/applications), click **New Application**, then **Bot**, and copy the token to `DISCORD_BOT_TOKEN`.
2. Turn on **Message Content Intent**.
3. Under OAuth2, select the scopes `bot` and `applications.commands`. Give it these permissions: View Channels, Read Message History, Send Messages (plus Manage Webhooks only if you turn on "Post via Remindly").
4. Invite it to your test server and run `/remindly message: PR #412 is up for review`.

### Slack app

1. At [api.slack.com/apps](https://api.slack.com/apps), click **Create New App**, choose **From manifest**, and paste `slack-manifest.yml`.
2. Turn on **Socket Mode** for local dev and put the app-level token in `SLACK_APP_TOKEN`.
3. Add the bot scopes `commands` and `chat:write`. Add the user scopes `chat:write` plus the Real-time Search scopes (check Slack's RTS docs for current names).
4. **Install to Workspace**, then run `/remindly` in any channel.
5. For production, set Request URL to `https://api.remindly.space/slack/events` and the OAuth redirect to `https://api.remindly.space/slack/oauth_redirect`.

## Environment variables

| Variable | Purpose |
|---|---|
| `DATABASE_URL`, `REDIS_URL` | Storage and queue |
| `LLM_CLASSIFY_MODEL`, `LLM_EXTRACT_MODEL`, `LLM_JUDGE_MODEL`, `EMBEDDING_MODEL` | Model IDs via LiteLLM |
| `DISCORD_BOT_TOKEN`, `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` | Discord |
| `SLACK_CLIENT_ID`, `SLACK_CLIENT_SECRET`, `SLACK_SIGNING_SECRET`, `SLACK_APP_TOKEN` | Slack |
| `TOKEN_ENCRYPTION_KEY`, `JWT_SECRET` | Security |
| `PUBLIC_API_URL`, `PUBLIC_APP_URL` | `https://api.remindly.space`, `https://app.remindly.space` |
| `CHECK_CONFIDENCE_THRESHOLD` | Minimum confidence to show a nudge (default `0.6`) |

## Development

```bash
make test     # unit + integration (recorded LLM responses)
make evals    # Diffscore regression suite
make lint     # ruff, mypy, eslint, tsc
```

Quality targets: nudge precision ≥ 70%, false alarms ≤ 10%, p95 ≤ 3 s, cost ≤ $0.002 per check.

## Roadmap

- [ ] **V0.1 (Discord):** ingest + backfill, memory pipeline, check engine, `/remindly` with nudges
- [ ] **V0.5 (Slack):** Bolt app, Block Kit modal, live Real-time Search, Add + Send as user, dashboard
- [ ] **V1.0:** public install pages, checklist mining, billing, evals in CI, launch
- [ ] **Later:** GitHub source, Slack Marketplace, Microsoft Teams, Outlook, Telegram, WhatsApp

## AWS hosting (draft, to review)

| Service | What it does | Cost |
|---|---|---|
| **EC2 t4g.small** | One server for everything: runs the API, worker, Discord bot, Postgres + pgvector and Redis in Docker | ~$13/month |
| **EBS** | 20 GB disk | ~$2/month |
| **Public IPv4 address** | Server address | ~$4/month |
| **Bedrock** | The LLM (a cheap model like Amazon Nova Lite or Claude Haiku) and Titan embeddings | ~$2–8/month while testing |
| **S3** | Nightly database backups | Pennies |
| **SSM Parameter Store (standard)** | Stores secrets and keys, instead of Secrets Manager | Free |
| **Caddy on the EC2** | Free HTTPS for `api.remindly.space`, so no $18/month load balancer is needed | Free |
| **S3 + CloudFront** | Hosts the dashboard and landing page | Basically free at this size |
| **AWS Budgets + CloudWatch basic** | Cost alerts and logs | Free |
| **DNS** | Keep it at the domain registrar or Cloudflare, or use Route 53 | Free, or $0.50/month on Route 53 |

**Estimated total:** ~$21–27/month while testing.

## Privacy

- **Slack:** messages are searched live for your check and never stored.
- **Discord:** only channels the admin allows are read. Deleted messages are deleted from memory.
- Drafts are not stored, and secrets are redacted before anything reaches an AI model.
- Data is never used to train models. Admins can wipe everything from the dashboard.

## License

Proprietary. © 2026 Tej Hagargi. All rights reserved.
