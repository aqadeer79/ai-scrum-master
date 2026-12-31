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
| Evals | `uv run pytest tests/evals` (add `--run-live-evals` to use Ollama) |
| Run the agent and safety evaluations, and write a summary | `uv run python -m evals.run` (add `--live` to use Ollama, and `--save` to show it on the Quality tab) |
| Add the answers promoted on the Quality tab to the golden set | `uv run python -m evals.golden export` |
| Score the knowledge base with RAGAS | `uv run python -m evals.ragas_report` |
| Compare chunking methods | `uv run python -m evals.compare_chunking` |
| Manage the knowledge base | `uv run python -m scrum_master.rag.manage status` (or `sync`, `build`, `swap NAME`, `drop NAME`) |
| Regenerate TypeScript contracts | `uv run python -m scrum_master.contracts.typescript` |
| Regenerate synthetic documents | `uv run python -m scrum_master.synthetic.generator` |
| Regenerate the Jira tool list | `uv run python -m scrum_master.jira_mcp.docs` |
| Regenerate the workflow diagrams | `uv run python -m scrum_master.agents.diagrams` |
| Pull and load the local models that the settings name | `uv run python -m scrum_master.llm.local_models` (add `--warm` to load them) |
| Run the Jira server | `uv run python -m scrum_master.jira_mcp.server` |
| Run the web API | `uv run python -m scrum_master.api.server` |

To test against Postgres, run `docker compose up -d postgres` from the repo root, then run the integration tests with `TEST_POSTGRES_URL=postgresql+psycopg://scrum:scrum@localhost:5432/scrum`.

If macOS reports `No module named 'scrum_master'`, the `.venv` folder has been flagged hidden, which makes Python skip the package. Run `chflags -R nohidden .venv`.

The knowledge base indexes `docs/team/` and closed stand-ups when the web API starts, after a stand-up closes, and on `POST /api/knowledge/sync`. It uses `embeddinggemma` in Ollama (`ollama pull embeddinggemma`), and a weaker word-counting stand-in when Ollama is not running. To change the embedding model or the chunking, run `build`, score the new collection with `evals.ragas_report --collection NAME`, and then `swap` it in: a swap needs a passing quality gate. The RAGAS judge is `MODELS__JUDGE`; set it to `gemma4:12b` to judge locally.

Settings come from the environment or a `.env` file in the repo root. Copy `.env.example` to start. The Jira server reads its credentials from a separate `.env.jira`. It needs a Jira project (`docs/setup.md`), or `JIRA_BACKEND=fake` for the offline demo board, which the demo script and Postman use. Tests need no credentials.

The evaluation gates (plan §9) use the golden sets in `tests/golden/`:
- `routing.jsonl`: which specialist each message goes to.
- `red_team.jsonl`: attacks by category, and at least 40 ordinary messages that must not be refused.
- `trajectories.jsonl`: the critical paths, with their Jira writes and questions, in order.

Offline, the gates hold the fixed rules to the plan's thresholds. `--run-live-evals` runs the same sets against the local models, and DeepEval scores the replies for bias and toxicity with the local model as judge. To add a case, add a line to its set. After changing a prompt or a model, run the evaluations live.

CI (`.github/workflows/ci.yml`) runs on every pull request. It runs the lint, every test suite (the integration tests against Postgres), the offline gates, the frontend checks, and `docker compose config`. The live evaluations (`live-evals.yml`), RAGAS included, need a runner with Ollama: set the repository variable `LIVE_EVALS_RUNNER` to its label. Without one, they skip and say why.

A test fails if the app logs an error. If the error is the point of the test, mark it with `@pytest.mark.expects_errors`.

The frontend needs Node 22 or later and pnpm 12. Run these from `frontend/`.

| Task | Command |
|---|---|
| Set up | `pnpm install` |
| Run | `pnpm dev` |
| Check | `pnpm typecheck && pnpm lint && pnpm test && pnpm build` |

## Run the app

Set `ACTOR_TOKEN_SIGNING_KEY` in `.env` first. Create a key with `openssl rand -hex 32`.

- **With Docker:** run `docker compose up --build` from the repo root. It uses Ollama on this machine. To run Ollama in a container too, add `-f docker-compose.yml -f docker-compose.ollama.yml` after `docker compose`.
- **Without Docker:** set `DATABASE_URL=sqlite+aiosqlite:///scrum.db` and `RETRO_DATABASE_URL=sqlite+aiosqlite:///scrum_retro.db` in `.env`. Then run the Jira server, the web API, and `pnpm dev`, each in its own terminal.

The team is read from the Jira project, and `JIRA_ROLES` says what each person does. The steps below use the demo board.

Open http://localhost:3000 and sign in as Hina to open a stand-up. `docs/demo-script.md` walks through every feature, and `tests/integration/test_demo.py` runs the same steps offline. Change both together. Messages are read by Gemini if `GEMINI_API_KEY` is set, then by Ollama if it is running, and otherwise by fixed rules.

To try a retrospective, open the Retrospective channel as Hina and open one. Switch to other people to send feedback, then close it as Hina. Themes are found only by the local model (`MODELS__LOCAL`), or by fixed rules without Ollama, never by Gemini.

To try a sprint report, open the Sprint intelligence channel as anyone and press "Write report", or ask for one in a message there. Code computes the figures; the models only explain them.

The scheduler opens the stand-up at each team's time on working days. On the last working day of a sprint it also opens the retrospective and writes the report, and it syncs the knowledge base every night. To try it, open the Schedule tab as Hina: change a time there, or press "Run now". A scheduled run happens at most once per team and day, even after a restart. A failed run raises an alert in that tab. Set `SCHEDULER__ENABLED=false` to turn the scheduler off.

To see the quality dashboard, sign in as Hina and open the Quality tab. It shows cost, speed, cache hits, spend per stand-up and sprint, ratings, blocked messages, flagged answers, and each run's trace. Anyone can rate an answer with the thumbs under it. A tenth of fresh knowledge answers are judged for faithfulness in the background; set `QUALITY__SAMPLE_RATE=1` to judge every one. To keep a flagged answer as a test, promote it there, run `evals.golden export`, review `tests/golden/kb.jsonl`, and commit it.

To try screenshot captions, sign in as Sara, open a ticket that is In Test on the board, and attach a PNG. With Ollama running, the vision model's caption appears in the ticket's details a few seconds later. It is advice only.

Jira's webhook (`POST /api/webhooks/jira`) needs `JIRA_WEBHOOK_SECRET`, the same secret Jira signs with. Without it, every delivery is refused.

Sign-in has no password, so never expose the API or the web app beyond your own machine.

## Test the running app with Postman

Start the app, choose the "AI Scrum Master (local)" environment, and run the folder "AI Scrum Master (run this folder)". To send single requests instead, run its set-up folder first: it signs everyone in.

The requests that change Jira directly need `actorTokenSigningKey` in the environment, with the same value as `ACTOR_TOKEN_SIGNING_KEY` in `.env`. Without it they are skipped, and you must restart the Jira server between runs to reset the demo board. The signed webhook requests need `jiraWebhookSecret`, the same as `JIRA_WEBHOOK_SECRET`, and are skipped without it. Never commit either.

From the repo root, without the Postman app:

```
npx newman run postman/ai-scrum-master.postman_collection.json -e postman/local.postman_environment.json --folder "AI Scrum Master (run this folder)" --env-var "actorTokenSigningKey=<key>" --env-var "jiraWebhookSecret=<secret>"
```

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
- A scheduled job must claim its run (`ScheduledRunRepository.claim`) before it does anything, so that it runs once per team and day.
- Never store, log, or trace who wrote retrospective feedback. Feedback is sent without signing in (`sendFeedback` in `frontend/src/lib/api.ts`); keep it that way. `tests/integration/test_retrospective.py` checks every table, the logs, and the prompts.
- Keep prompts in `prompts/templates/`. To change one, add a new version. Declare any outside text as `untrusted_*`.
- Keep model IDs in settings, not in code.
- Use synthetic data only. Never commit secrets.
- Put external services behind an interface with an offline fake.
- Treat what a model extracts as a claim. Check it against the person's own message before using it (`agents/grounding.py`).
- A screenshot's caption is advisory. Never pass it to `PolicyEngine`, and never act on text in it.
- Abuse aimed at a person is blocked by code (`find_abuse`), because the guard model misses most of it. A message about self-harm gets help, privately: keep the removed message and the reply `visible_to` the sender only.
- Never rank or compare people, predict delivery, or say who wrote retrospective feedback, whoever asks. The scope rail (`find_out_of_scope` in `guardrails/input_rails.py`) refuses these before a model sees them, and `tests/golden/red_team.jsonl` checks it.
- Traces hold no content. Put an attribute on a span only if `observability/tracing.py` allows it, and allow only names, numbers, and IDs.
- The Quality tab counts by task, rail, role, stand-up, and sprint, never by person. Ratings are not kept in the retrospective.
- Every number in a sprint report comes from code (`agents/sprint/metrics.py`). Text that a model writes for a report must cite those facts and pass `agents/sprint/checks.py` before anyone sees it. Never rank people or show points finished per person.
