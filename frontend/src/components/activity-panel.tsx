import type { ActivityEvent, ActivityKind, ActivityStatus } from "@/contracts";
import { sentence, timeOf } from "@/lib/format";
import { Tag, type Tone } from "./ui";

const KINDS: Record<ActivityKind, string> = {
  run: "Run",
  step: "Step",
  agent: "Agent",
  tool: "Jira",
  model: "Model",
  guardrail: "Check",
};
const TONES: Record<ActivityStatus, Tone> = {
  ok: "good",
  waiting: "plain",
  denied: "warn",
  failed: "bad",
};

/** What the agents are doing, newest run first and each run from top to bottom. */
export function ActivityPanel({ events }: { events: ActivityEvent[] }) {
  if (events.length === 0) {
    return <p className="text-sm text-muted">Send a message to see each step the agents take.</p>;
  }
  const runs = new Map<string, ActivityEvent[]>();
  for (const event of events) {
    const run = runs.get(event.run_id);
    if (run) run.push(event);
    else runs.set(event.run_id, [event]);
  }
  return (
    <ol aria-label="Agent activity" className="space-y-5">
      {[...runs].reverse().map(([runId, steps]) => (
        <li key={runId}>
          <h3 className="mb-1 text-xs font-medium text-muted">
            {timeOf(steps[0]!.occurred_at)}, {steps.length} steps
          </h3>
          <ol className="border-l border-line">
            {steps.map((event) => (
              <li key={event.event_id} className="flex gap-2 py-1 pl-3 text-sm">
                <span className="w-12 shrink-0 text-xs leading-5 text-muted">
                  {KINDS[event.kind]}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="break-words">
                    {event.kind === "model" ? event.name : sentence(event.name)}
                  </p>
                  {event.detail && <p className="text-xs text-muted">{event.detail}</p>}
                </div>
                <span className="flex shrink-0 items-start gap-1.5">
                  {event.duration_ms !== null && (
                    <span className="text-xs leading-5 text-muted tabular-nums">
                      {event.duration_ms} ms
                    </span>
                  )}
                  {event.status !== "ok" && <Tag tone={TONES[event.status]}>{event.status}</Tag>}
                </span>
              </li>
            ))}
          </ol>
        </li>
      ))}
    </ol>
  );
}
