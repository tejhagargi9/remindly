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
| **Slack** | `/remindly` opens a modal with nudges, Add and Send (posts as you) | Live: Slack's Real-time Search API at check time. **Nothing from Slack is stored.** | 🟡 V0.5 |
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
  web/            Next.js landing site (remindly.space), deployed on Vercel
  api/            FastAPI: health checks, the Slack app, the check engine, the dashboard API
  worker/         arq jobs: backfill, threading, fact extraction, embeddings, supersede
  discord_bot/    discord.py gateway: ingest and the /remindly command
packages/
  core/           shared: settings, database models, LLM client (LiteLLM), token crypto, logging
  prompts/        versioned prompts (classify, extract, judge)
evals/            golden datasets + Diffscore configs
infra/            docker-compose, Dockerfile, Alembic migrations
tests/            unit + integration tests for the Python services
```

The Python services are one [uv](https://docs.astral.sh/uv/) workspace (root `pyproject.toml`, one `uv.lock`). The dashboard (`app.remindly.space`) is served from `apps/web` at `/app` by a host rewrite, so it shares the brand tokens and one deployment.

## Local setup

**You need:** Docker, [uv](https://docs.astral.sh/uv/) (it installs Python 3.12+ for you), a free [Groq](https://console.groq.com) API key (`GROQ_API_KEY`) and a [Voyage](https://dashboard.voyageai.com) key (`VOYAGE_API_KEY`), a test Discord server, and a free test Slack workspace. `make` is optional: each Makefile target is a single command you can run directly.

```bash
git clone https://github.com/<you>/remindly.git && cd remindly
cp .env.example .env                 # then fill in API keys as you need them

# Everything in Docker: Postgres (pgvector), Redis, migrations, API, worker
docker compose -f infra/docker-compose.yml up -d --build          # = make up
curl localhost:8000/ready            # {"status":"ok","checks":{"database":"ok","redis":"ok"}}

# Add the Discord bot once DISCORD_BOT_TOKEN is set
docker compose -f infra/docker-compose.yml --profile discord up -d --build
```

To run a service from your editor instead (faster reloads), start just the databases and use the workspace's virtualenv:

```bash
docker compose -f infra/docker-compose.yml up -d db redis         # = make deps
uv sync                                                            # = make install
uv run alembic -c infra/alembic.ini upgrade head                   # = make migrate
uv run uvicorn remindly_api.main:app --reload --port 8000
uv run arq remindly_worker.main.WorkerSettings                     # new terminal
uv run python -m remindly_discord                                  # new terminal
```

The landing site is separate: `cd apps/web && npm install && npm run dev`.

### Discord app

1. In the [Discord Developer Portal](https://discord.com/developers/applications), click **New Application**.
   - Copy the **Application ID** to `DISCORD_CLIENT_ID`.
   - Under **OAuth2**, copy the **Client Secret** to `DISCORD_CLIENT_SECRET`.
2. Under **Bot**, click **Reset Token** and copy the token to `DISCORD_BOT_TOKEN`. Then turn on **Message Content Intent** on the same page.
3. Optional but handy in development: put your test server's ID in `DISCORD_DEV_GUILD_ID` so slash commands show up instantly. Without it they register globally. (Turn on Developer Mode in Discord, then right-click the server and choose **Copy Server ID**.)
4. Start the bot with `uv run python -m remindly_discord`, or with Docker using `--profile discord`.
5. Add it to your server. Open the link from `uv run python -m remindly_discord invite`, or `http://localhost:8000/install/discord` if the API is running. Remindly asks for View Channels, Send Messages and Read Message History, plus Manage Webhooks so `/remindly` can post a checked message for you in one click (untick it on the invite screen to turn posting off).
6. In the server, run **`/remindly-setup`**. It needs the Manage Server permission. Pick the channels Remindly may read; it reads nothing until you do.

**What Remindly does with servers and channels:**
- A new server or channel is recorded but **not read** until an admin allows it.
- Taking a channel off the list deletes what Remindly stored from it.
- Removing Remindly from a server deletes everything stored for that server, even if the bot was offline at the time; it catches up when it restarts.

### Slack app

Slack only talks to HTTPS URLs, so local development needs a tunnel to your API. There is no Socket Mode path: the OAuth redirect would still have to be HTTPS, so a tunnel is required either way.

1. **Start a tunnel** to port 8000 and keep the terminal open:

   ```bash
   cloudflared tunnel --url http://localhost:8000     # or: ngrok http 8000
   ```

   Put the `https://…` URL it prints into `PUBLIC_API_URL` in `.env`. It has to match the app's redirect URL exactly, so if the tunnel URL changes you update both.

2. **Create the app.** At [api.slack.com/apps](https://api.slack.com/apps) click **Create New App** → **From a manifest**, pick your test workspace, and paste `slack-manifest.yml`. Replace every `https://api.remindly.space` in it with your tunnel URL first.

3. **Copy the credentials** from **Settings → Basic Information** into `.env`:

   | In Slack | In `.env` |
   |---|---|
   | App Credentials → Client ID | `SLACK_CLIENT_ID` |
   | App Credentials → Client Secret (**Show**) | `SLACK_CLIENT_SECRET` |
   | App Credentials → Signing Secret (**Show**) | `SLACK_SIGNING_SECRET` |

   You also need `TOKEN_ENCRYPTION_KEY`; generate one with `uv run python -m remindly_core.crypto`. Slack tokens are stored, and Remindly refuses to store a token it can't encrypt, so the Slack routes stay switched off until that key is set. The API logs `api.slack_disabled` with the names of whatever is missing.

4. **Restart the API**, then open `http://localhost:8000/install/slack` and approve the install. That one link does both jobs: it installs Remindly for the workspace and connects your own account.

5. Run `/remindly <your message>` in a channel, or `/remindly` on its own for a box to write in. A modal opens with your message, what it's missing, an **Add** button per suggestion, **Check again**, and **Send**, which posts it as you.

6. **For production**, set `PUBLIC_API_URL=https://api.remindly.space` and use the manifest's own URLs. Nothing else changes.

**What Remindly does with Slack:** there is no channel allow-list, because nothing from Slack is stored. A check searches Slack live with the token of the person running it, so it can only see what they can already see. Remindly never asks for the DM search scopes (`search:read.im`, `search:read.mpim`), and a test enforces that. Removing the app deletes everything stored for the workspace, and a revoked token is forgotten rather than retried.

A Slack check calls [`assistant.search.context`](https://docs.slack.dev/reference/methods/assistant.search.context) at most `SLACK_SEARCH_MAX_QUERIES` times: once with the draft itself (the search is semantic) and once with the concrete things it names, a PR number or its rarest words. Results from both are merged with the same rank fusion and recency decay the Discord side uses, so nudges rank alike on either platform. Slack paces a member at about ten searches a minute across every app they use, so Remindly stays under that (`SLACK_SEARCH_PER_MINUTE`) and a check that runs out of budget falls back to its checklist rules rather than failing.

Two things follow from the evidence being live and per-person, and the engine enforces both for any source marked `ephemeral` (see `packages/core/src/remindly_core/check/evidence.py`):

- **Nothing is cached.** Two members see different things in Slack, so a cache keyed by the draft would hand one person's results to another. Only Discord checks reuse `CHECK_CACHE_SECONDS`.
- **No nudge text is written down.** A nudge's wording paraphrases what the search found, so for Slack the stored row keeps the kind, the confidence and a permalink and nothing more. That is all the feedback loop and the dashboard need, and it keeps "nothing from Slack is stored" true of the database as well as the search.

If Slack's search is unavailable for a workspace or the person's token no longer carries the scopes, the check says so and what to do about it instead of reporting a clean draft.

**The modal keeps its own state.** Slack hands the whole view back on every click, so your message lives in the input block and each suggestion rides in its button's `value` (`apps/api/src/remindly_api/slack/views.py`). Nothing is held on the server between clicks, which is forced rather than chosen: a Slack check's nudges are never stored, so there would be nothing to read back, and a Redis copy would quietly undo the promise above. `private_metadata` carries the channel and the ids of the nudges shown — never anything anyone wrote — so that pressing **Send** without adding a nudge can be recorded as passing it over. There is no dismiss button; that is the dismissal.

Two details that follow from Slack's own rules. A `trigger_id` expires in about three seconds and a check takes longer, so the modal opens first and is filled in afterwards. And a suggestion with a blank in it (`Environment: <staging/production>`) goes into the box as-is rather than opening a second dialog, because the box is editable right there — **Send** then refuses until the blanks are filled, which also stops Slack rendering the leftover `<…>` as a broken link.

### Dashboard API

The dashboard (`app.remindly.space`, a separate Next.js app) reads from the API under `/dashboard/*`, signed in with **Sign in with Slack**.

| Endpoint | What it does |
|---|---|
| `GET /auth/slack/login` | Sends you to Slack to say who you are |
| `GET /auth/slack/callback` | Slack sends you back; sets the session cookie and lands you on the dashboard |
| `POST /auth/logout` | Ends the session in Redis, not just the cookie |
| `GET /dashboard/me` | Who you are, which workspace, and whether you installed Remindly there |
| `GET /dashboard/overview?days=30` | Checks, nudges, how often a nudge was acted on, by kind and by day |
| `DELETE /dashboard/data` | Deletes everything Remindly holds for the workspace. Whoever installed it only |

**Signing in is not connecting.** The sign-in is OpenID Connect and asks Slack for `openid` and `profile` — who you are, nothing more — on its own, separately from the connect flow that asks for search. Opening the dashboard can't widen anyone's token, and a test (`tests/test_slack_links.py`) keeps the two sets of scopes apart. You can only sign in to a workspace with Remindly installed; there are no passwords and no accounts.

**It shows counts, not content.** No draft is stored and, for Slack, no nudge wording either, so there is no feed of what people wrote. What there is: how many checks ran and how they came out, how many nudges were added, passed over or called not useful, and which *kinds* of nudge people actually take. There's no workspace id in any path: everything is scoped by the session, so there is nothing to tamper with.

**Sessions** are opaque tokens in Redis rather than JWTs, so signing out really signs you out, and wiping a workspace can end every session in it. Redis holds a hash of each token, not the token. The cookie is `HttpOnly`, `Secure` over HTTPS and `SameSite=Lax` (so it survives the redirect back from Slack without being handed to any site that asks). The API allows exactly one browser origin, `PUBLIC_APP_URL`.

**"Admin"** means whoever installed Remindly in the workspace: it's the only such fact the database holds. Wiping deletes the workspace row, every table referencing it cascades, and everyone there is signed out.

**Setting it up.** Re-apply `slack-manifest.yml` (or your local `slack-manifest.dev.yml`) so the app has the sign-in's redirect URL, `<PUBLIC_API_URL>/auth/slack/callback`, and the `openid` and `profile` user scopes. Members' existing connections are unaffected: the connect flow keeps asking for exactly what it asked for before.

### Dashboard UI

The dashboard lives in `apps/web` alongside the marketing site, at `/app`, and `src/middleware.ts` maps `app.remindly.space` onto that path — one deployment, one set of brand tokens, and the promised URL. It's `noindex` and disallowed in `robots.txt`, and never in the sitemap.

It renders in the browser rather than on the server: the session cookie belongs to the API's domain, so a server render has nobody to ask. Nothing here is public, so there's nothing to gain from rendering it ahead of time.

**What it shows.** Checks run, how many found something, the share of nudges added, and the typical check time as four tiles; then checks per day, and which kinds of nudge people take. Colour does one job — deep lime is Remindly working (a check that found something, a suggestion taken), the brand grey is the remainder — so the two charts read the same way. Every value in a tooltip is also in the **All the numbers** table, and each bar is focusable with the same text a hover gives.

**Signed out**, it offers Sign in with Slack *or* Discord, and says in words whatever came back on `?error=` — `not_installed`, `expired`, `cancelled`, `slack` or `discord`.

**Both platforms at once.** Connect Slack and Discord and you see both: signing in with the second one widens the session rather than replacing it, and the switcher in the header lists Slack workspaces and Discord servers together. Whichever platform isn't connected yet is offered at the bottom of that menu, so the second one is two clicks from the first.

A session therefore holds an identity per platform — you are a Slack user id in a workspace and a Discord user id in a server, and Remindly has no account saying those are one person. Everything that asks "who are you" asks it *of the workspace being read*, the admin check included: installing one server doesn't make you an admin of another you happen to be in. Signing in to a platform again re-states that platform's workspaces (a server you've left stops showing) and leaves the other platform's alone.

The workspace travels as a query parameter, so it is checked against the session on every request — `/me`, `/overview` and the destructive one alike.

**Running it locally** takes two settings, because Slack only calls back to HTTPS while the dashboard is on `localhost`:

```bash
# .env (the API)
PUBLIC_APP_URL=http://localhost:3000
SESSION_COOKIE_SAMESITE=none      # the two are cross-site in development
DASHBOARD_PATH=/app               # locally the dashboard isn't at the root

# apps/web/.env.local (the dashboard)
NEXT_PUBLIC_API_URL=https://<your-tunnel>.ngrok-free.dev
```

Then `npm run dev` in `apps/web` and open `http://localhost:3000/app`. In production neither is needed: `app.` and `api.remindly.space` share a site, so `lax` works and the cookie stays off cross-site requests.

**Once you're signed in, the landing page stops being yours.** `/` and `/connected` redirect to the dashboard, and keep doing so until you sign out. That's decided in `src/middleware.ts`, not in the page, so there's no flash of marketing first.

It reads a marker cookie the dashboard writes on this site's own domain. The real session cookie belongs to the API's domain and is HttpOnly, so the website can't see it — and without something it *can* see, gating the landing page would mean a cross-origin API call on every visit, including every anonymous one, on the page that most needs to be fast. The marker carries no identity and grants nothing: forging it gets you the dashboard's sign-in screen, which is where you'd have ended up anyway. The dashboard clears it when the session ends, so an expired session doesn't strand you.

`/privacy`, `/security` and `/terms` are never gated — the dashboard links to them.

**Deploying** needs `app.remindly.space` added to the same Vercel project as `remindly.space`; the middleware does the rest. Set `NEXT_PUBLIC_COOKIE_DOMAIN=.remindly.space` so the marker is readable from both hosts.

## Environment variables

| Variable | Purpose |
|---|---|
| `DATABASE_URL`, `REDIS_URL` | Storage and queue |
| `LLM_CLASSIFY_MODEL`, `LLM_EXTRACT_MODEL`, `LLM_JUDGE_MODEL`, `EMBEDDING_MODEL` | Model IDs via LiteLLM |
| `DISCORD_BOT_TOKEN`, `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` | Discord |
| `SLACK_CLIENT_ID`, `SLACK_CLIENT_SECRET`, `SLACK_SIGNING_SECRET` | Slack. All three plus `TOKEN_ENCRYPTION_KEY` are needed, or the Slack routes aren't mounted |
| `SLACK_SEARCH_MAX_QUERIES`, `SLACK_SEARCH_LIMIT`, `SLACK_SEARCH_DAYS` | Slack live search: calls per check (default `2`), results per call (max and default `20`), how far back to look (default `90` days, `0` for all of it) |
| `SLACK_SEARCH_PER_MINUTE`, `SLACK_SEARCH_TIMEOUT_SECONDS` | Searches a member may spend in a minute (default `8`, under Slack's ~10) and how long one may take (default `4`) |
| `TOKEN_ENCRYPTION_KEY`, `JWT_SECRET` | Security. `TOKEN_ENCRYPTION_KEY` encrypts stored Slack tokens: `uv run python -m remindly_core.crypto` |
| `PUBLIC_API_URL`, `PUBLIC_APP_URL` | `https://api.remindly.space`, `https://app.remindly.space`. `PUBLIC_APP_URL` is also the one origin allowed to call the API with a cookie |
| `SESSION_TTL_HOURS`, `SESSION_COOKIE_NAME`, `SESSION_COOKIE_DOMAIN` | Dashboard sign-in: how long a session lasts (default two weeks), its cookie, and the cookie's domain (empty locally; `.remindly.space` in production) |
| `SESSION_COOKIE_SAMESITE` | `lax` in production; `none` for local development, where the dashboard and the tunnelled API are cross-site. Refused in production |
| `DASHBOARD_PATH` | Where signing in lands under `PUBLIC_APP_URL`: `/` in production, `/app` locally |
| `NEXT_PUBLIC_API_URL` | **apps/web**: where the dashboard calls the API (`https://api.remindly.space`) |
| `DASHBOARD_DEFAULT_DAYS` | The overview's period when none is asked for (default `30`) |
| `CHECK_CONFIDENCE_THRESHOLD` | Minimum confidence to show a nudge (default `0.6`) |
| `CHECK_MAX_NUDGES` | Most nudges shown per check (default `3`) |
| `CHECK_CACHE_SECONDS` | Same draft in the same channel reuses the result for this long (default `600`) |
| `CHECK_LLM_MAX_WAIT_SECONDS` | Longest a check waits for the LLM rate budget before falling back (default `4`) |
| `INTERNAL_API_TOKEN` | Shared secret for `/internal/*`; required in production |

## Development

```bash
make test        # unit + integration tests (integration needs `make deps`)
make test-unit   # unit tests only, nothing needs to be running
make lint        # ruff, format check, mypy, and model/migration drift check
make migration m="add foo"   # new Alembic migration from model changes
```

CI (`.github/workflows/backend.yml`) runs lint, migrations and all tests against Postgres + Redis on every push and pull request.

The memory pipeline works like this: the bot stores messages from allowed channels → the worker groups them into conversations → once a conversation has been quiet for `EXTRACTION_QUIET_SECONDS`, the model extracts facts (each linked to the message that proves it) → facts are embedded with Voyage and checked against older ones, which are marked superseded when replaced. Edits and deletes re-run extraction for that conversation. Calls are paced under `LLM_TOKENS_PER_MINUTE` for Groq's free tier. If an embedding call is rate limited (Voyage's free tier without a payment method allows about 3 requests a minute), the retry finishes the embedding without extracting again.

That pipeline is Discord's. Slack has no pipeline: a check searches Slack at the moment it runs (`apps/api/src/remindly_api/slack/search.py`) and keeps nothing, so there is nothing to ingest, group, extract or embed.

Quality targets: nudge precision ≥ 70%, false alarms ≤ 10%, p95 ≤ 3 s, cost ≤ $0.002 per check.

## Roadmap

- [x] **Phase 0 (foundation):** uv workspace, shared core, database schema + migrations, Docker stack, API/worker/bot skeletons, CI
- [x] **Phase 1a (Discord install):** install/uninstall tracking, `/remindly-setup` channel allow-list, install link
- [x] **Phase 1b (Discord memory):** live message ingest + history backfill, conversation grouping, fact extraction (Groq `gpt-oss`), Voyage embeddings (`voyage-3.5-lite`, 1024 dims), superseding outdated facts, secret redaction
- [x] **Phase 1c (check engine):** skip casual → classify → entities → retrieve (vector + keyword + entity + channel, RRF, recency) → rule checklist → LLM judge with fallbacks → rank; `POST /internal/check`, nudge feedback, drafts never stored
- [x] **Phase 1d (`/remindly`):** private nudges with sources; Add / Add all / Not useful / Copy / Edit buttons; one-click "Post" as the user via a channel webhook (Copy instead when Manage Webhooks is off)
- [x] **Phase 2a (Slack install):** app manifest, OAuth install and per-member connect in one flow, tokens encrypted at rest, Redis-backed single-use OAuth state, uninstall and token-revocation handling, Enterprise Grid keys
- [x] **Phase 2b (Slack live search):** the check engine takes a pluggable evidence source; Slack's `assistant.search.context` searched as the person, merged with the same rank fusion and recency decay, paced under Slack's per-member limit, never cached and never stored; `/remindly <message>` replies with real nudges
- [x] **Phase 2c (Slack `/remindly`):** Block Kit modal opened inside the `trigger_id` window, your message editable in place, one line per nudge with Add beside it, Check again, and Send that posts as you with your own token; the view carries its own state, so nothing is kept server-side, and sending without adding is the dismissal
- [x] **Phase 2d (dashboard API):** Sign in with Slack (OpenID Connect, identity scopes only, kept apart from the connect flow), opaque sessions in Redis, `/dashboard/me`, `/dashboard/overview` (counts, kinds, daily, how often nudges are acted on — never content), and `DELETE /dashboard/data` for whoever installed it
- [x] **Phase 2f (Discord on the dashboard):** sign in with Discord as well as Slack, hold both in one session, and switch between every workspace and server you share with Remindly
- [x] **Phase 2e (dashboard UI):** the dashboard at `app.remindly.space`, served from `apps/web` by a host rewrite — sign-in, four headline tiles, checks per day, which nudges people take, a table view of every number, and deleting everything for whoever installed it
- [ ] **V0.5 (Slack):** shipping it — hosting the API and worker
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
