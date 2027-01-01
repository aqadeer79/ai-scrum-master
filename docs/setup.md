# Project setup guide

How to get the AI Scrum Master running on your machine, from a fresh clone to a first stand-up.

You need no accounts or API keys to try it: the Jira board, calendar, team, and documents all have offline stand-ins. You must create a signing key, and choose the demo board or your Jira project.

The commands are for macOS or Linux. On Windows, use WSL 2; nobody has tested that yet.

## What runs

| Part | Address | What it does |
|---|---|---|
| Web app | http://localhost:3000 | The Next.js interface you use |
| Web API | http://localhost:8000 | FastAPI: agents, guardrails, scheduler |
| Jira server | http://localhost:8765 | The only part that talks to Jira. Serves a demo board by default |
| Database | `localhost:5432` with Docker, or two SQLite files without | Stand-ups, messages, audit log, and a separate retrospective database |
| Ollama (optional) | http://localhost:11434 | Runs the local models |

## Choose a route

- **Docker:** one command starts everything, on Postgres. Best for trying the app or giving a demo.
- **Without Docker:** three terminals, on SQLite. Best for changing the code, because the web app reloads as you edit.

## 1. Install the tools

| Tool | Version | Docker route | Without Docker |
|---|---|---|---|
| Git | any recent | Yes | Yes |
| [Docker Desktop](https://docs.docker.com/get-started/get-docker/) | any recent, with Compose v2 | Yes | No |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | any recent | Only for tests and backend commands | Yes |
| Python | 3.12 | Same as uv | Yes; `uv` downloads it if it is missing |
| [Node.js](https://nodejs.org/) | 22 or later | Only for frontend work | Yes |
| pnpm | 12 | Only for frontend work | Yes |
| [Ollama](https://ollama.com/download) | any recent | Optional | Optional |

Install pnpm with npm. Recent Node versions no longer include Corepack, so do not rely on it:

```
npm install --global pnpm@12.29.0
```

## 2. Get the code

```
git clone https://github.com/aqadeer79/ai-scrum-master.git
cd ai-scrum-master
```

## 3. Create your settings

From the repo root:

```
cp .env.example .env
openssl rand -hex 32
```

Open `.env` and paste the output as the signing key:

```
ACTOR_TOKEN_SIGNING_KEY=<the 64 characters you just generated>
```

Generate your own key; do not share one. Git ignores `.env`. Never commit it.

Choose where tickets come from. For the demo board used below, create `.env.jira` in the repo root with one line:

```
JIRA_BACKEND=fake
```

For your own Jira project, see [Your Jira project](#your-jira-project).

**Only for the route without Docker,** also replace these two lines in `.env`:

```
DATABASE_URL=sqlite+aiosqlite:///scrum.db
RETRO_DATABASE_URL=sqlite+aiosqlite:///scrum_retro.db
```

## 4. Start the app

### With Docker

Start Docker Desktop, then run this from the repo root:

```
docker compose up --build
```

The first build takes longest, because it downloads the images and packages. The services start in order, and the web app comes last. Press Ctrl+C to stop.

If you have Ollama on your machine, the API uses it. To run Ollama in a container instead, use the command below. The first start downloads about 10 GB of models. On a Mac, prefer the Ollama app: a container cannot use the GPU, so it is much slower.

```
docker compose -f docker-compose.yml -f docker-compose.ollama.yml up --build
```

### Without Docker

Use three terminals, each starting from the repo root. Start them in this order.

**Terminal 1, the Jira server:**

```
cd backend
uv sync
uv run python -m scrum_master.jira_mcp.server
```

**Terminal 2, the web API:**

```
cd backend
uv run python -m scrum_master.api.server
```

**Terminal 3, the web app:**

```
cd frontend
pnpm install
pnpm dev
```

The tables are created on the first start, and the Jira server adds the team. Run both backend commands from `backend/`: the SQLite paths are relative, so starting one elsewhere gives it a separate, empty database.

`pnpm dev` also generates `frontend/AGENTS.md`. Do not commit it.

## 5. Check that it works

```
curl http://localhost:8765/healthz      # ok
curl http://localhost:8000/api/health   # {"status":"ok"}
```

Then try a stand-up:

1. Open http://localhost:3000 and sign in as **Hina**, the Scrum Master. There is no password.
2. Press **Open stand-up**.
3. Use **Signed in as** to switch to **Ali**, and send:
   ```
   DFR-101 is ready for test. Build 1.4.2
   ```
4. The assistant asks for a merge request link and testing notes. Answer:
   ```
   MR https://git.example.com/mr/7, testing notes: checked guest and signed-in checkout
   ```
5. It replies that DFR-101 moved to Ready for Test, and names the policy that allowed it.

Without a model, fixed rules read the messages, so type them exactly as shown.

| Person | Role |
|---|---|
| Hina | Scrum Master. The only one who sees the Quality tab and can change the schedule |
| Ali, Zara | Developers |
| Sara | QA |
| Omar | Product delivery manager |

[`demo-script.md`](demo-script.md) walks through every feature.

> **Keep it on your machine.** Anyone who can reach the app can sign in as anyone. Never expose it to a network.

## 6. Optional services

Restart the app after changing `.env` or `.env.jira`. With Docker, run `docker compose up` again: `docker compose restart` does not reread them.

### Local models (recommended)

With Ollama you can word messages freely, and you get better knowledge answers and screenshot captions. Start Ollama, then run this from `backend/`:

```
uv run python -m scrum_master.llm.local_models --warm
```

It downloads any missing model and loads each one:

| Model | Size | Used for |
|---|---|---|
| `gemma4:12b` | 7.7 GB | Reading messages, retrospectives, screenshots |
| `shieldgemma:2b` | 1.7 GB | Safety checks |
| `embeddinggemma` | 0.6 GB | Searching the knowledge base |

### Gemini

Create a paid API key in [Google AI Studio](https://aistudio.google.com/) and set `GEMINI_API_KEY` in `.env`. Most tasks then use Gemini first and fall back to the local model. Retrospectives never use Gemini. Usage is billed to the key's owner.

### Your Jira project

The app reads and writes everything about tickets, sprints, and the team in Jira. Run `cp .env.jira.example .env.jira` and set:

```
JIRA_BACKEND=cloud
JIRA_PROJECT_KEY=<your project key>
JIRA_SITE_URL=https://<your-site>.atlassian.net
JIRA_EMAIL=<your Atlassian email>
JIRA_API_TOKEN=<your API token>
JIRA_BOARD_ID=<the number in the board's URL>
JIRA_ROLES={"sara@example.com": "qa", "omar@example.com": "pdm"}
```

- **Token:** create one at https://id.atlassian.com/manage-profile/security/api-tokens. Choose the kind without scopes. It can do everything your account can, so keep it private.
- **Project:** use a private test project, because the app changes its tickets. It needs a sprint that is running, and the statuses To Do, In Development, Ready for Test, In Test, Ready to Showcase, Ready to Release, and Done. If yours have other names, map them with `JIRA_STATUS_NAMES`.
- **Team:** everyone who can be assigned tickets in the project can sign in. Jira does not say what they do, so `JIRA_ROLES` does: `dev`, `qa`, `pdm`, or `scrum_master`. Name each person by email address, or by full name if Jira hides their address. Anyone else is a developer, and the project's lead is the Scrum Master. New people appear within 10 minutes; a changed role needs a restart of the Jira server. Someone whose address is hidden can do everything except be invited to a meeting.
- **Database:** use a new one. A database that holds the demo team is refused.
- **Changes made in Jira:** the board in the app looks for them every minute.
- **Demo history:** past sprint reports and blockers in `docs/team/` are left out, because your project does not have those sprints. Replace the other files there with your team's own.

Keep Jira credentials in `.env.jira`, never in `.env`, so that only the Jira server gets them.

### The offline demo board

For a demo or for development without Jira, `.env.jira` needs one line: `JIRA_BACKEND=fake`. You get Team Phoenix and its synthetic tickets, which start fresh with the Jira server.

### Other integrations

- **Google Calendar:** set the three `GOOGLE_CALENDAR_*` values in `.env`. Without them, a fake calendar is used.
- **Jira webhook:** set `JIRA_WEBHOOK_SECRET` in `.env` (`openssl rand -hex 24`), and give Jira the same secret. Without it, every delivery is refused.

## 7. Run the checks

Run these before you open a pull request. CI runs them too. They need no credentials or models.

From `backend/`:

```
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

The full test suite takes about four minutes. For a quicker check, run one folder, such as `uv run pytest tests/unit`.

From `frontend/`:

```
pnpm typecheck && pnpm lint && pnpm test && pnpm build
```

Locally, the integration tests use SQLite. To run them on Postgres, as CI does, run this from the repo root:

```
docker compose up -d postgres
cd backend
TEST_POSTGRES_URL=postgresql+psycopg://scrum:scrum@localhost:5432/scrum uv run pytest tests/integration
```

## 8. Reset to a clean state

This deletes all your local stand-ups, messages, and audit entries.

- **With Docker:** run `docker compose down -v`, then `docker compose up --build`.
- **Without Docker:** stop the Jira server and the web API, delete `backend/scrum.db` and `backend/scrum_retro.db`, and start both again.

To reset only the demo board, restart the Jira server.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Set ACTOR_TOKEN_SIGNING_KEY`, or `create one with openssl rand -hex 32` | The key is missing from `.env`. The file must be in the repo root. See step 3 |
| A validation error for `actor_token_signing_key` | The key is shorter than 32 characters. Generate a new one |
| `Cannot connect to the Docker daemon` or `failed to connect to the docker API` | Docker Desktop is not running |
| `port is already allocated` or `address already in use` | Something else uses port 3000, 8000, 8765, or 5432. Find it with `lsof -nP -iTCP:8000 -sTCP:LISTEN`. A Postgres already on your machine often holds 5432 |
| The API cannot connect to port 5432, without Docker | `.env` still has the Postgres URLs. Use the SQLite ones from step 3 |
| `pnpm: command not found` | Run `npm install --global pnpm@12.29.0` |
| `No module named 'scrum_master'` on macOS | The `.venv` folder was flagged hidden. From `backend/`, run `chflags -R nohidden .venv` |
| `Cannot build the knowledge base with embeddinggemma` in the API log | Ollama is not running. This is only a warning: a simpler search is used |
| The first answer is very slow | Ollama is loading the model. Run the `--warm` command from step 6 first |
| The web app opens but shows no team members | The API is not running, or not ready yet. Check its health address in step 5 |
| The retrospective and sprint report do not start on their own | The demo sprint has fixed dates, 21 December 2026 – 3 January 2027. After that, open them by hand, or press **Run now** on the Schedule tab |

## Where to go next

- [`README.md`](../README.md): what the project does, and its settings.
- [`AGENTS.md`](../AGENTS.md): every command, and the rules for changing the code. Read the rules before your first change.
- [`plan.md`](../plan.md): the requirements and the design.
- [`decision-log.md`](decision-log.md): why things are the way they are.
