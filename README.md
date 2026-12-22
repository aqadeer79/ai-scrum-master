# AI Scrum Master

A proof of concept of an assistant that takes routine administration off a Scrum Master's plate, while every change stays governed, private, and auditable. It runs stand-ups, moves Jira tickets when the evidence is complete, schedules meetings, answers process questions from the team's own documents, runs anonymous retrospectives, and writes sprint reports.

Everything here is synthetic: the team ("Team Phoenix"), its Jira board, and its documents. It is built with Google ADK, FastAPI, Next.js, Postgres with pgvector, Gemini, and Gemma models in Ollama.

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

Open http://localhost:3000 and sign in as Hina, the Scrum Master. Everyone else is a team member: Ali and Zara (developers), Sara (QA), and Omar (product delivery manager). Follow [the demo script](docs/demo-script.md), or open a stand-up and send an update.

Sign-in has no password, so never expose the API or the web app beyond your own machine.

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

The tests and the evaluation gates need no credentials or models. `evals.run --live` runs the same evaluations against the local models. CI runs all of this on every pull request.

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
