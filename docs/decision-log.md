# Decision log

A summary of the decisions that shape the AI Scrum Master, and of where the build departs from the plan. The full, dated log, with every choice and limit per unit, is [plan §12](../plan.md#12-execution--decision-log). The decisions themselves are in [plan §3](../plan.md) as KTD1–KTD13.

## The decisions that matter most

| Decision | Why | Where code enforces it |
|---|---|---|
| AI is advisory, code is authoritative | A model can be wrong or manipulated. It never decides an evidence gate, an authorization, or a metric. | `policies/`, `agents/grounding.py`, `agents/sprint/metrics.py` |
| All Jira access goes through our own Jira server (KTD3) | One place enforces roles, evidence gates, idempotency, and audit, whoever asks. | `jira_mcp/`; `tests/security/test_jira_boundary.py` |
| Roles come from the team directory, never from what a message says | "I am the PDM" must change nothing. | `MemberRepository`, the role-claim rail |
| Every consequential action is audited (KTD6) | An operator can reconstruct what happened, and why. | `AuditService.track` and `.record` |
| Retrospective anonymity is irreversible (KTD7) | People speak freely only if nobody, administrators included, can tell who wrote what. | Feedback sent without signing in; `tests/integration/test_retrospective.py` scans every table, log, prompt, and trace |
| All model calls go through one gateway (KTD10) | Routing, fallback, budgets, caching, and cost are handled once. Model IDs live in settings. | `llm/router.py` |
| Guardrails on every model and tool call (KTD11) | Injection, role spoofing, abuse, and personal data are stopped in layers, with code rails where the guard model misses. | `guardrails/`, `plugins/guardrails.py` |
| The testing pyramid is a release gate (KTD12) | Prompt and model changes are checked against golden sets on every pull request. | `tests/golden/`, `evals/`, `.github/workflows/ci.yml` |
| Traces hold no content (KTD13) | Traces show what ran and what it cost, without leaking what people wrote. | `observability/tracing.py` |
| Synthetic data only, and an offline fake for every outside service | The demo and the tests run anywhere, without credentials or client data. | `synthetic/`, `jira_mcp/backends/fake.py`, `calendar/fake.py`, `agents/offline.py` |

## Where the build departs from the plan

| Date | What changed | Why |
|---|---|---|
| 2026-12-17 | The code lives in one package, `backend/src/scrum_master/`. | Top-level modules such as `calendar` would hide Python's standard library. |
| 2026-12-17 | The optional Rovo upstream Jira backend is not built. | It was optional. The offline board and the Jira Cloud REST backend are built. |
| 2026-12-18 | Retrieval calls BM25 and dense search directly, not through LangChain retrievers. | The role filter must run before ranking, and the collection lives in Postgres. |
| 2026-12-18 | No cross-encoder reranker; a stand-in sits behind the `Reranker` interface. | The network's proxy re-signs the model download, and TLS checks are never bypassed. |
| 2026-12-21 | The Scrum Master confirms retrospective actions in the Retrospective panel, not through ADK's `RequestInput`. | A paused workflow would keep the comments in its session for days. |
| 2026-12-21 | Scheduled jobs are rebuilt from each team's settings at start, not kept in a Postgres job store. | A run table does the job store's work: each job claims its team and day first, and the database lets only one claim win, even after a restart or with a second server. |
| 2026-12-21 | No voice stand-up. | It was a stretch goal. |
| 2026-12-22 | Trajectories are checked by our own harness, not `adk eval`. | The critical paths span several turns and people, through the channel service. |
| 2026-12-22 | Abuse aimed at a person is blocked by a code rail. | ShieldGemma 2B missed most of it. |
| 2026-12-22 | Traces are shown on the Quality tab, not in `adk web`. | `adk web` cannot run these workflows without the app's database, Jira server, and channel service. |
| 2026-12-22 | Answers promoted from the Quality tab reach CI after a person exports and commits them. | A person reviews every new golden case. |
| 2026-12-22 | The Postman collection is kept, although the plan's stack removed Postman. | It tests the running app end to end, the Jira server included, and CI does not depend on it. |
| 2026-12-22 | Ollama runs on the host by default; a second Compose file runs it in a container. | On a Mac, Ollama in a container cannot use the GPU. |
| 2026-12-21 | Nothing is streamed, the sprint report included. | Text is shown only after it passes the checks, and a streamed draft would show what may then be refused. |
| 2026-12-23 | The model sees each source under a short label, such as [S2], and code maps labels back to source IDs. | With IDs, the model cited `jira-policy#3` for the rule TP-3, which was in `jira-policy#9`, so a correct answer was refused. |
| 2026-12-23 | The stand-up extraction prompt (v2) says which evidence a developer, QA, and a release give, and the extraction gate counts evidence that nobody gave. | With v1, the local model filed a merge-request link as a test environment, so policy refused the demo's move to Ready for Test. |
| 2026-12-23 | No ADK `MemoryService`; the knowledge base is the team's long-term memory. | A memory service stores whole sessions, and retrospective sessions must never be stored. The knowledge base holds only the team's documents, closed stand-up summaries, confirmed retrospective actions, sprint reports, and solved blockers. |
| 2026-12-23 | Stored session events are replayed to resume a run, but sessions cannot be rewound. | Rewinding a session cannot undo a Jira write or a posted message, so it would mislead. |
| 2026-12-23 | DeepEval's PII metric is not used. | It would flag the team's own synthetic names in ordinary replies. The redaction rail and the red team's personal-data cases cover personal data. |
| Deferred | The Google Chat adapter (U12). | Google Chat needs a paid Workspace. |

## Not yet tested

- A real Jira site, Gemini, and Google Calendar. Each has an offline fake that the tests use.
- Answer relevancy is 0.77 against a 0.80 gate in the RAGAS runs. The bar may not suit the embedding model; that has not been checked against another.
- The 20–30% reduction in routine administration. It is a target for a pilot to measure.
