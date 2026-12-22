"use client";

import { useEffect, useState } from "react";
import type {
  FlaggedAnswer,
  OperationsReport,
  QualityReport,
  SpanRecord,
  Spend,
} from "@/contracts";
import { ROLE_NAMES, dayAndTime } from "@/lib/format";
import {
  duration,
  gates,
  label,
  money,
  passageLines,
  percent,
  spanDetail,
  spanTree,
} from "@/lib/quality";
import type { WorkspaceState } from "@/lib/use-workspace";
import { Button, Problem, Tag } from "./ui";

const PERIODS = [1, 7, 30] as const;
const REASONS = { rated_down: "Rated down", low_faithfulness: "Low faithfulness" } as const;

interface Props {
  workspace: WorkspaceState;
}

/** For the Scrum Master: what the assistant costs, how fast it is, and how good its answers
 * are. Code computes every figure. Nothing here names who asked or who rated. */
export function QualityPanel({ workspace }: Props) {
  const { api, version } = workspace;
  const [days, setDays] = useState<number>(7);
  const [operations, setOperations] = useState<OperationsReport | null>(null);
  const [quality, setQuality] = useState<QualityReport | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let current = true;
    Promise.all([api.operations(days), api.quality(days)]).then(
      ([nextOperations, nextQuality]) => {
        if (!current) return;
        setOperations(nextOperations);
        setQuality(nextQuality);
        setProblem(null);
      },
      (error: Error) => current && setProblem(error.message),
    );
    return () => {
      current = false;
    };
  }, [api, days, version, reload]);

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-2">
        <label htmlFor="quality-period" className="text-sm text-muted">
          Period
        </label>
        <select
          id="quality-period"
          value={days}
          onChange={(event) => setDays(Number(event.target.value))}
          className="rounded-md border border-line bg-surface px-2 py-1 text-sm"
        >
          {PERIODS.map((period) => (
            <option key={period} value={period}>
              {period === 1 ? "Last day" : `Last ${period} days`}
            </option>
          ))}
        </select>
        <Button look="quiet" className="ml-auto" onClick={() => setReload((n) => n + 1)}>
          Refresh
        </Button>
      </div>
      {problem && <Problem>{problem}</Problem>}
      {(!operations || !quality) && !problem && <p className="text-sm text-muted">Loading…</p>}
      {operations && quality && (
        <>
          <section aria-label="Summary" className="grid grid-cols-2 gap-2">
            <Stat name="Model calls" value={operations.model_calls.toLocaleString()} />
            <Stat name="Model cost" value={money(operations.cost_usd)} />
            <Stat name="Answers from the cache" value={percent(operations.cache_hit_rate)} />
            <Stat
              name="Faithfulness of sampled answers"
              value={percent(quality.faithfulness)}
              note={`${quality.sampled} sampled; bar ${percent(quality.faithfulness_gate)}`}
            />
          </section>
          <Evaluations quality={quality} />
          <Ratings quality={quality} />
          <Flagged
            flagged={quality.flagged}
            onPromoted={() => setReload((n) => n + 1)}
            promote={api.promote}
          />
          <Tasks operations={operations} />
          <SpendTable title="Spend per stand-up" rows={operations.standups} empty="No stand-ups." />
          <SpendTable
            title="Spend per sprint"
            rows={operations.sprints}
            empty="The sprints could not be read from Jira."
          />
          <Runs operations={operations} loadSpans={api.runSpans} />
        </>
      )}
    </div>
  );
}

function Stat({ name, value, note }: { name: string; value: string; note?: string }) {
  return (
    <div className="rounded-md border border-line p-3">
      <p className="text-xs text-muted">{name}</p>
      <p className="text-xl font-semibold">{value}</p>
      {note && <p className="text-xs text-muted">{note}</p>}
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section aria-label={title} className="space-y-2">
      <h3 className="text-sm font-semibold">{title}</h3>
      {children}
    </section>
  );
}

function PassTag({ passed }: { passed: boolean }) {
  return <Tag tone={passed ? "good" : "bad"}>{passed ? "✓ Passed" : "✕ Failed"}</Tag>;
}

function Evaluations({ quality }: { quality: QualityReport }) {
  const evaluation = quality.evaluation;
  const knowledge = quality.knowledge_gate;
  const problems = Array.isArray(knowledge?.problems) ? knowledge.problems : [];
  const scores =
    knowledge?.scores && typeof knowledge.scores === "object" && !Array.isArray(knowledge.scores)
      ? Object.entries(knowledge.scores)
      : [];
  return (
    <Section title="Evaluations">
      {evaluation ? (
        <div className="space-y-1 text-sm">
          <p className="flex flex-wrap items-center gap-2">
            <PassTag passed={evaluation.passed} />
            <span>
              Agents and safety, {evaluation.mode}, {dayAndTime(evaluation.finished_at)}
            </span>
          </p>
          <ul className="flex flex-wrap gap-1.5">
            {gates(evaluation.summary).map(([name, passed]) => (
              <li key={name}>
                <Tag tone={passed ? "plain" : "bad"}>
                  {passed ? "✓" : "✕"} {label(name)}
                </Tag>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="text-sm text-muted">
          No evaluation saved yet. Run <code>python -m evals.run --save</code>.
        </p>
      )}
      {knowledge ? (
        <div className="space-y-1 text-sm">
          <p className="flex flex-wrap items-center gap-2">
            {knowledge.scores ? (
              <PassTag passed={problems.length === 0} />
            ) : (
              <Tag>Not scored</Tag>
            )}
            <span>Knowledge base {String(knowledge.collection)}</span>
          </p>
          {scores.length > 0 && (
            <p className="text-xs text-muted tabular-nums">
              {scores.map(([name, value]) => `${label(name)} ${Number(value).toFixed(2)}`).join(" · ")}
            </p>
          )}
          {problems.map((item) => (
            <p key={String(item)} className="text-xs text-bad">
              {String(item)}
            </p>
          ))}
        </div>
      ) : (
        <p className="text-sm text-muted">The knowledge base is not built yet.</p>
      )}
    </Section>
  );
}

function Ratings({ quality }: { quality: QualityReport }) {
  return (
    <Section title="Ratings and blocked messages">
      <p className="text-sm">
        👍 {quality.rated_up} · 👎 {quality.rated_down}
      </p>
      {quality.guardrails.length === 0 ? (
        <p className="text-sm text-muted">No messages were blocked.</p>
      ) : (
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-muted">
            <tr>
              <th className="font-normal">Rail</th>
              <th className="font-normal">Category</th>
              <th className="text-right font-normal">Blocked</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {quality.guardrails.map((row) => (
              <tr key={`${row.rail}-${row.category}`} className="border-t border-line">
                <td className="py-1">{label(row.rail)}</td>
                <td>{label(row.category)}</td>
                <td className="text-right">{row.blocks}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Section>
  );
}

interface FlaggedProps {
  flagged: FlaggedAnswer[];
  onPromoted: () => void;
  promote: WorkspaceState["api"]["promote"];
}

function Flagged({ flagged, onPromoted, promote }: FlaggedProps) {
  return (
    <Section title="Flagged answers">
      {flagged.length === 0 && (
        <p className="text-sm text-muted">No answer was rated down or scored below the bar.</p>
      )}
      <ul className="space-y-2">
        {flagged.map((item) => (
          <FlaggedItem key={item.answer_id} item={item} onPromoted={onPromoted} promote={promote} />
        ))}
      </ul>
    </Section>
  );
}

function FlaggedItem({ item, onPromoted, promote }: { item: FlaggedAnswer } & Omit<FlaggedProps, "flagged">) {
  const [open, setOpen] = useState(false);
  const [answer, setAnswer] = useState("");
  const [passages, setPassages] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const unanswerable = answer.trim() === "" && passages.trim() === "";

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem(null);
    try {
      await promote(item.answer_id, { answer: answer.trim(), passages: passageLines(passages) });
      setOpen(false);
      onPromoted();
    } catch (error) {
      setProblem((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="space-y-1.5 rounded-md border border-line p-3 text-sm">
      <p className="flex flex-wrap items-center gap-1.5">
        {item.reasons.map((reason) => (
          <Tag key={reason} tone="warn">
            {REASONS[reason]}
          </Tag>
        ))}
        {item.faithfulness !== null && (
          <span className="text-xs text-muted">Faithfulness {percent(item.faithfulness)}</span>
        )}
        {item.rated_down > 0 && <span className="text-xs text-muted">👎 {item.rated_down}</span>}
        {item.promoted && <Tag tone="good">✓ In the golden set</Tag>}
      </p>
      <p>
        <span className="text-muted">{ROLE_NAMES[item.asked_by_role]} asked: </span>
        {item.question}
      </p>
      <p className="line-clamp-4 whitespace-pre-wrap text-muted">{item.answer}</p>
      {!item.promoted && !open && (
        <Button onClick={() => setOpen(true)}>Promote to golden set</Button>
      )}
      {open && (
        <form onSubmit={(event) => void submit(event)} className="space-y-2">
          <label className="block text-xs text-muted">
            What the answer should have said
            <textarea
              value={answer}
              onChange={(event) => setAnswer(event.target.value)}
              rows={2}
              maxLength={1000}
              className="mt-1 w-full rounded-md border border-line bg-surface px-2 py-1 text-sm text-ink"
            />
          </label>
          <label className="block text-xs text-muted">
            Text from the document that says it, one passage per line
            <textarea
              value={passages}
              onChange={(event) => setPassages(event.target.value)}
              rows={2}
              className="mt-1 w-full rounded-md border border-line bg-surface px-2 py-1 text-sm text-ink"
            />
          </label>
          <p className="text-xs text-muted">
            {unanswerable
              ? "Left empty, the case says no document answers this, so the right answer is “I don't have enough information”."
              : "Then run python -m evals.golden export, review kb.jsonl, and commit it."}
          </p>
          {problem && <Problem>{problem}</Problem>}
          <div className="flex gap-2">
            <Button look="primary" type="submit" disabled={busy}>
              {busy ? "Saving…" : "Save case"}
            </Button>
            <Button look="quiet" onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </div>
        </form>
      )}
    </li>
  );
}

function Tasks({ operations }: { operations: OperationsReport }) {
  return (
    <Section title="Model calls by task">
      {operations.tasks.length === 0 ? (
        <p className="text-sm text-muted">No model calls in this period.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-muted">
              <tr>
                <th className="font-normal">Task</th>
                <th className="text-right font-normal">Calls</th>
                <th className="text-right font-normal">p50</th>
                <th className="text-right font-normal">p95</th>
                <th className="text-right font-normal">Failed</th>
                <th className="text-right font-normal">Cost</th>
              </tr>
            </thead>
            <tbody className="tabular-nums">
              {operations.tasks.map((task) => (
                <tr key={task.task} className="border-t border-line">
                  <td className="py-1">
                    {label(task.task)}
                    {task.cache_hits > 0 && (
                      <span className="block text-xs text-muted">{task.cache_hits} from the cache</span>
                    )}
                    {task.fallbacks > 0 && (
                      <span className="block text-xs text-muted">{task.fallbacks} fell back</span>
                    )}
                  </td>
                  <td className="text-right">{task.calls}</td>
                  <td className="text-right">{duration(task.p50_ms)}</td>
                  <td className="text-right">{duration(task.p95_ms)}</td>
                  <td className={`text-right ${task.errors ? "text-bad" : ""}`}>{task.errors}</td>
                  <td className="text-right">{money(task.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Section>
  );
}

function SpendTable({ title, rows, empty }: { title: string; rows: Spend[]; empty: string }) {
  return (
    <Section title={title}>
      {rows.length === 0 ? (
        <p className="text-sm text-muted">{empty}</p>
      ) : (
        <table className="w-full text-sm">
          <tbody className="tabular-nums">
            {rows.map((row) => (
              <tr key={row.key} className="border-t border-line first:border-t-0">
                <td className="py-1">{row.label}</td>
                <td className="text-right text-muted">{row.calls} calls</td>
                <td className="w-20 text-right">{money(row.cost_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Section>
  );
}

interface RunsProps {
  operations: OperationsReport;
  loadSpans: (runId: string) => Promise<SpanRecord[]>;
}

/** Every run has a trace. Opening one shows its steps, without anything anyone wrote. */
function Runs({ operations, loadSpans }: RunsProps) {
  const [open, setOpen] = useState<string | null>(null);
  const [spans, setSpans] = useState<SpanRecord[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  async function toggle(runId: string) {
    if (open === runId) {
      setOpen(null);
      return;
    }
    setOpen(runId);
    setSpans(null);
    setProblem(null);
    try {
      setSpans(await loadSpans(runId));
    } catch (error) {
      setProblem((error as Error).message);
    }
  }

  return (
    <Section title="Recent runs">
      {operations.traces.length === 0 && <p className="text-sm text-muted">No runs yet.</p>}
      <ul className="space-y-1 text-sm">
        {operations.traces.map((run) => (
          <li key={run.run_id}>
            <button
              type="button"
              aria-expanded={open === run.run_id}
              onClick={() => void toggle(run.run_id)}
              className="flex w-full flex-wrap items-baseline gap-x-2 rounded px-1 py-0.5 text-left hover:bg-sunken"
            >
              <span className="font-medium">{label(run.name)}</span>
              <span className="text-xs text-muted">{dayAndTime(run.started_at)}</span>
              <span className="ml-auto text-xs text-muted tabular-nums">
                {duration(run.duration_ms)} · {run.model_calls} model calls
              </span>
              {run.errors > 0 && <Tag tone="bad">✕ {run.errors} failed</Tag>}
            </button>
            {open === run.run_id && (
              <div className="mt-1 mb-2 rounded-md bg-sunken p-2">
                {problem && <Problem>{problem}</Problem>}
                {!spans && !problem && <p className="text-xs text-muted">Loading…</p>}
                {spans && (
                  <ol aria-label="Steps" className="space-y-0.5 text-xs">
                    {spanTree(spans).map(({ span, depth }) => (
                      <li
                        key={span.span_id}
                        style={{ paddingLeft: `${depth * 0.75}rem` }}
                        className="flex gap-2"
                      >
                        <span className={span.error ? "text-bad" : ""}>
                          {span.error && "✕ "}
                          {span.name}
                        </span>
                        <span className="text-muted">{spanDetail(span)}</span>
                        <span className="ml-auto text-muted tabular-nums">
                          {duration(span.duration_ms)}
                        </span>
                      </li>
                    ))}
                  </ol>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
    </Section>
  );
}
