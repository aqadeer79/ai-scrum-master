import type { JsonValue, SpanRecord } from "@/contracts";

/** "$0.0042", "$1.25", or "Free" for local models. */
export function money(usd: number): string {
  if (usd === 0) return "Free";
  if (usd < 0.01) return `$${usd.toFixed(4)}`;
  return `$${usd.toFixed(2)}`;
}

export const percent = (share: number | null | undefined) =>
  share === null || share === undefined ? "–" : `${Math.round(share * 100)}%`;

export function duration(ms: number): string {
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  return `${Math.round(ms / 60_000)} min`;
}

/** "knowledge_answer" as "Knowledge answer". */
export const label = (name: string) =>
  name ? name.charAt(0).toUpperCase() + name.slice(1).split("_").join(" ") : "–";

/** Spans in the order to show them, each with how deep it sits under the run's root. */
export function spanTree(spans: SpanRecord[]): { span: SpanRecord; depth: number }[] {
  const ids = new Set(spans.map((span) => span.span_id));
  const children = new Map<string | null, SpanRecord[]>();
  for (const span of spans) {
    const parent = span.parent_id && ids.has(span.parent_id) ? span.parent_id : null;
    children.set(parent, [...(children.get(parent) ?? []), span]);
  }
  const rows: { span: SpanRecord; depth: number }[] = [];
  const visit = (parent: string | null, depth: number) => {
    const sorted = [...(children.get(parent) ?? [])].sort((a, b) =>
      a.started_at.localeCompare(b.started_at),
    );
    for (const span of sorted) {
      rows.push({ span, depth });
      visit(span.span_id, depth + 1);
    }
  };
  visit(null, 0);
  return rows;
}

/** What a span is about: its model call, or the model an agent asked for. */
export function spanDetail(span: SpanRecord): string {
  const at = span.attributes;
  const parts = [
    at["model.task"] && `${label(String(at["model.task"]))} on ${at["model.model"]}`,
    at["model.fallback_from"] && `after ${at["model.fallback_from"]} failed`,
    at["model.input_tokens"] !== undefined &&
      `${Number(at["model.input_tokens"]) + Number(at["model.output_tokens"] ?? 0)} tokens`,
    !at["model.task"] && at["gen_ai.request.model"] && String(at["gen_ai.request.model"]),
  ];
  return parts.filter(Boolean).join(", ");
}

/** The gates of an evaluation summary, as name and whether it passed. */
export function gates(summary: Record<string, JsonValue> | undefined): [string, boolean][] {
  const found = summary?.gates;
  if (!found || typeof found !== "object" || Array.isArray(found)) return [];
  return Object.entries(found).map(([name, passed]) => [name, passed === true]);
}

/** Passages typed one per line, without blank lines. */
export const passageLines = (text: string) =>
  text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
