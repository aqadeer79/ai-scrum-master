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
| Evals (from U5) | `uv run pytest tests/evals` |
| Regenerate TypeScript contracts | `uv run python -m scrum_master.contracts.typescript` |
| Regenerate synthetic documents | `uv run python -m scrum_master.synthetic.generator` |

To test against Postgres, run `docker compose up -d postgres` from the repo root, then run the integration tests with `TEST_POSTGRES_URL=postgresql+psycopg://scrum:scrum@localhost:5432/scrum`.

Settings come from the environment or a `.env` file in the repo root. Copy `.env.example` to start. Tests need no credentials.

## Layout

- `backend/src/scrum_master/`: the Python package. Each subpackage's docstring says what it is for and which unit fills it in.
- `frontend/src/contracts/index.ts`: generated from the Pydantic contracts. Do not edit it.
- `docs/team/`: generated synthetic documents. Edit the generator, not the files.

## Rules

- AI is advisory and code is authoritative. A model never decides an evidence gate, an authorization, or a metric value.
- Only `jira_mcp` may call Jira.
- Resolve a person's role from `MemberRepository`, never from message text or tool arguments.
- Wrap consequential external actions in `AuditService.track`, and record policy denials with `AuditService.record`.
- Never store, log, or trace who wrote retrospective feedback.
- Keep prompts in `prompts/templates/`. To change one, add a new version. Declare any outside text as `untrusted_*`.
- Keep model IDs in settings, not in code.
- Use synthetic data only. Never commit secrets.
- Put external services behind an interface with an offline fake.
