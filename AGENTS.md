# AI Scrum Master: guide for coding agents

`plan.md` is the source of truth. Work is split into units U1–U13 (§4), each with GitHub issues. Record any deviation in its decision log (§12).

## Commands

Run these from `backend/`. Python 3.12 and `uv` are required.

| Task | Command |
|---|---|
| Set up | `uv sync` |
| Lint | `uv run ruff check .` |
| Format | `uv run ruff format .` |
| Unit tests | `uv run pytest tests/unit` |
| Integration tests | `uv run pytest tests/integration` |
| Jira MCP tests | `uv run pytest tests/mcp` |
| Security tests | `uv run pytest tests/security` |
| Evals (from U13) | `uv run pytest tests/evals` |
| Regenerate TypeScript contracts | `uv run python -m scrum_master.contracts.typescript` |
| Regenerate synthetic documents | `uv run python -m scrum_master.synthetic.generator` |
| Regenerate the Jira tool list | `uv run python -m scrum_master.jira_mcp.docs` |
| Run the Jira server | `uv run python -m scrum_master.jira_mcp.server` |
| Run the web API | `uv run python -m scrum_master.api.server` |

To test against Postgres, run `docker compose up -d postgres` from the repo root, then run the integration tests with `TEST_POSTGRES_URL=postgresql+psycopg://scrum:scrum@localhost:5432/scrum`.

If macOS reports `No module named 'scrum_master'`, the `.venv` folder has been flagged hidden, which makes Python skip the package. Run `chflags -R nohidden .venv`.

Settings come from the environment or a `.env` file in the repo root. Copy `.env.example` to start. The Jira server reads its credentials from a separate `.env.jira`; without one it uses the offline board. Tests need no credentials.

The frontend needs Node 22 or later and pnpm 12. Run these from `frontend/`.

| Task | Command |
|---|---|
| Set up | `pnpm install` |
| Run | `pnpm dev` |
| Check | `pnpm typecheck && pnpm lint && pnpm test && pnpm build` |

## Run the app

Set `ACTOR_TOKEN_SIGNING_KEY` in `.env` first. Create a key with `openssl rand -hex 32`.

- **With Docker:** run `docker compose up --build` from the repo root.
- **Without Docker:** set `DATABASE_URL=sqlite+aiosqlite:///scrum.db` and `RETRO_DATABASE_URL=sqlite+aiosqlite:///scrum_retro.db` in `.env`. Then run the Jira server, the web API, and `pnpm dev`, each in its own terminal.

Open http://localhost:3000 and sign in as Hina to open a stand-up. Messages are read by Gemini if `GEMINI_API_KEY` is set, then by Ollama if it is running, and otherwise by fixed rules.

Sign-in has no password, so never expose the API or the web app beyond your own machine.

## Layout

- `backend/src/scrum_master/`: the Python package. Each subpackage's docstring says what it is for and which unit fills it in.
- `frontend/src/`: the web app. `lib/` holds data and formatting, and `components/` holds the screens.
- `frontend/src/contracts/index.ts`: generated from the Pydantic contracts. Do not edit it.
- `postman/`: requests for the API and the outside services.
- `docs/team/`: generated synthetic documents. Edit the generator, not the files.

## Rules

- AI is advisory and code is authoritative. A model never decides an evidence gate, an authorization, or a metric value.
- Only `jira_mcp/backends/` may call Jira. `tests/security/test_jira_boundary.py` enforces this.
- Ask `PolicyEngine` before any Jira write. Pass it only facts that code has verified.
- Resolve a person's role from `MemberRepository`, never from message text or tool arguments.
- Wrap consequential external actions in `AuditService.track`, and record policy denials with `AuditService.record`.
- Never store, log, or trace who wrote retrospective feedback.
- Keep prompts in `prompts/templates/`. To change one, add a new version. Declare any outside text as `untrusted_*`.
- Keep model IDs in settings, not in code.
- Use synthetic data only. Never commit secrets.
- Put external services behind an interface with an offline fake.
- Treat what a model extracts as a claim. Check it against the person's own message before using it (`agents/grounding.py`).
