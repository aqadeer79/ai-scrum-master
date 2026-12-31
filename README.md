# AI Scrum Master

A proof of concept of an assistant that takes routine administration off a Scrum Master's plate, while every change stays governed, private, and auditable. It runs stand-ups, moves Jira tickets when the evidence is complete, schedules meetings, answers process questions from the team's own documents, runs anonymous retrospectives, and writes sprint reports.

Everything here is synthetic: the team ("Team Phoenix"), its Jira board, and its documents. It is built with Google ADK, FastAPI, Next.js, Postgres with pgvector, Gemini, and Gemma models in Ollama.

- [`docs/setup.md`](docs/setup.md): how to set up the project on your machine, step by step.
- [`plan.md`](plan.md): the requirements, the design, and the decision log (§12).
- [`docs/demo-script.md`](docs/demo-script.md): the 15-minute demo, click by click.
- [`docs/pitch-one-pager.md`](docs/pitch-one-pager.md): the case for a pilot.
- [`docs/decision-log.md`](docs/decision-log.md): the main decisions, and where the build departs from the plan.
- [`AGENTS.md`](AGENTS.md): every command, and the rules for anyone changing the code.

## How it stays safe

- **Code decides; models advise.** A model proposes a ticket move. The Jira server's policy gates check the evidence and the person's role from the team directory, and refuse anything else. Every write is audited.
- **Only the Jira server talks to Jira,** with a signed token for each request. No tool can delete anything.
- **Retrospective feedback is anonymous by design.** It is sent without signing in, and nothing stores, logs, or traces who wrote it. Retrospectives use only the local model.
- **Guardrails** block role claims, instructions hidden in messages or tickets, and abuse, and they remove personal data. The assistant never ranks people or predicts delivery.
- **It keeps working offline.** Without Gemini, the local Gemma models answer; without them, fixed rules do.

## Run it

Create the settings first. From the repo root:

```
cp .env.example .env
openssl rand -hex 32    # paste it as ACTOR_TOKEN_SIGNING_KEY in .env
```

Set `GEMINI_API_KEY` in `.env` to use Gemini. Leave it empty to use only local models.

### With Docker

```
docker compose up --build
```

This starts Postgres, the Jira server (with the offline demo board), the web API, and the web app. The API uses Ollama on this machine if it is running. To get its models ready, run `uv run python -m scrum_master.llm.local_models` from `backend/`.

On a machine without Ollama, run it in a container too. The first start downloads about 10 GB of models.

```
docker compose -f docker-compose.yml -f docker-compose.ollama.yml up --build
```

### Without Docker

You need Python 3.12 with `uv`, and Node 22 or later with pnpm 12. In `.env`, set:

```
DATABASE_URL=sqlite+aiosqlite:///scrum.db
RETRO_DATABASE_URL=sqlite+aiosqlite:///scrum_retro.db
```

Then run each of these in its own terminal:

```
cd backend && uv sync && uv run python -m scrum_master.jira_mcp.server
cd backend && uv run python -m scrum_master.api.server
cd frontend && pnpm install && pnpm dev
```

### Then

Open http://localhost:3000. With the demo board, sign in as Hina, the Scrum Master. Everyone else is a team member: Ali and Zara (developers), Sara (QA), and Omar (product delivery manager). Follow [the demo script](docs/demo-script.md), or open a stand-up and send an update.

Sign-in has no password, so never expose the API or the web app beyond your own machine.

## Settings

Settings come from `.env` (copy `.env.example`); the Jira server reads `.env.jira` (copy `.env.jira.example`). Only `ACTOR_TOKEN_SIGNING_KEY` and a Jira project, or `JIRA_BACKEND=fake`, are required. Every other outside service is optional, with an offline stand-in.

| Setting | What it does | Without it |
|---|---|---|
| `GEMINI_API_KEY` | Uses the paid Gemini API for the fast and frontier tiers | The local models answer |
| `.env.jira` with `JIRA_SITE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, `JIRA_BOARD_ID` | Uses your Jira Cloud project for the team, sprints, and tickets | The Jira server does not start, unless `JIRA_BACKEND=fake` chooses the synthetic demo board |
| `GOOGLE_CALENDAR_CLIENT_ID`, `_CLIENT_SECRET`, `_REFRESH_TOKEN` | Books real Google Calendar invites with Meet links | A fake calendar with synthetic free and busy times |
| `JIRA_WEBHOOK_SECRET` | Accepts Jira's signed webhooks | Every webhook is refused |

**Model tiers.** Each task uses a tier, and each tier names a model: `MODELS__GUARD` (ShieldGemma), `MODELS__LOCAL` (Gemma), `MODELS__FAST` and `MODELS__FAST_FALLBACK` (Gemini), `MODELS__FRONTIER` (Gemini), `MODELS__JUDGE` for evaluations, `MODELS__VISION` for screenshots, and `MODELS__EMBEDDING` for the knowledge base. The defaults are in `backend/src/scrum_master/config/settings.py`. A model whose name starts with `gemini-` uses the Gemini API, and any other runs in Ollama. If a model fails, the next one in its tier's chain answers, and finally, for most tasks, the fixed rules. The judge never falls back, so that scores stay comparable. Retrospectives use only local models, whatever is set.

**Budgets.** Each run is limited to 8 model calls, 12 workflow steps, and 50,000 tokens (`BUDGETS__*`), and a sprint report to 24, 30, and 150,000 (`REPORT_BUDGETS__*`). A run that goes over is stopped and handed to the Scrum Master. Costs are computed from the prices in the settings and shown on the Quality tab. Set a budget alert on the Google Cloud billing account behind the Gemini key too: the app cannot see what Google bills.

**Schedule.** Each team's stand-up time, window, working days, and retrospective and report times are in `TEAMS`. The Scrum Master can change them on the Schedule tab. `SCHEDULER__ENABLED=false` turns the scheduler off.

**Synthetic data.** The team, its board, and the documents in `docs/team/` come from one generator: `uv run python -m scrum_master.synthetic.generator` writes the documents again. Sprint 14, the running sprint, is 21 December 2026 – 3 January 2027.

## Check it

From `backend/`:

```
uv run ruff check .
uv run pytest
uv run python -m evals.run
```

From `frontend/`:

```
pnpm typecheck && pnpm lint && pnpm test && pnpm build
```

The tests and the evaluation gates need no credentials or models. `evals.run --live` runs the same evaluations against the local models. CI runs all of this on every pull request, and a test scans every committed file for keys and tokens.

With Ollama running, `uv run pytest tests/evals --run-live-evals` also has DeepEval judge replies for bias and toxicity, and sprint reports for a tone that does not judge people. `MODELS__JUDGE=gemma4:12b uv run python -m evals.ragas_report` scores the knowledge base with RAGAS: faithfulness, answer relevancy, and context recall are gated, and context precision, answer correctness, and context entity recall are reported.

The Postman collection in `postman/` tests the running app. [`AGENTS.md`](AGENTS.md) says how to run it.

## Layout

| Folder | What it holds |
|---|---|
| `backend/src/scrum_master/` | The Python package: agents, the model gateway, guardrails, the Jira server, the knowledge base, the scheduler, and the web API |
| `backend/tests/` | Unit, integration, Jira server, security, and evaluation tests, and the golden sets |
| `backend/evals/` | The evaluation runner and reports |
| `frontend/src/` | The web app |
| `docs/team/` | The synthetic team documents that the knowledge base answers from |
| `docs/diagrams/` | The agent workflows, generated from the code |
| `postman/` | Requests and checks for the running app |
