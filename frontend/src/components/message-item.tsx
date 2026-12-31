"use client";

import { useState } from "react";
import type { ChannelMessage, JiraWriteResult, Prompt, Rating, TeamMember } from "@/contracts";
import { timeOf } from "@/lib/format";
import { type LocalMessage, auditIds, blocks, boldParts, citedText } from "@/lib/messages";
import { Button, Problem, Tag, type Tone } from "./ui";
import type { AuditFilter } from "./workspace";

interface Props {
  message: LocalMessage;
  me: TeamMember;
  nameOf: (id: string | null) => string;
  onAnswer: (message: ChannelMessage, value: string) => Promise<void>;
  onResend: (message: LocalMessage) => Promise<void>;
  onShowAudit: (filter: AuditFilter) => void;
  onRate: (messageId: string, rating: Rating) => Promise<unknown>;
  /** Show it as a line in a log, below something that matters more. */
  quiet?: boolean;
}

/** One line of a log: the time, then what was said. The list sets the small, muted text. */
export function LogEntry({ sentAt, children }: { sentAt: string; children: React.ReactNode }) {
  return (
    <li className="flex gap-3">
      <time dateTime={sentAt} className="w-16 shrink-0">
        {timeOf(sentAt)}
      </time>
      <div className="min-w-0 max-w-prose flex-1 space-y-1 break-words">{children}</div>
    </li>
  );
}

export function MessageItem({
  message,
  me,
  nameOf,
  onAnswer,
  onResend,
  onShowAudit,
  onRate,
  quiet = false,
}: Props) {
  const fromMember = message.sender === "member";
  const author = fromMember ? nameOf(message.member_id) : "AI Scrum Master";
  const forMe = message.reply_to === me.member_id;
  const audited = auditIds(message);
  const results = message.outcomes.flatMap((outcome) => outcome.results);

  const details = (
    <>
      {message.citations.length > 0 && <Sources message={message} quiet={quiet} />}

      {(results.length > 0 || audited.length > 0) && (
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
          {results.map((result, index) => (
            <ResultTag key={index} result={result} />
          ))}
          {audited.length > 0 && (
            <button
              type="button"
              className={`underline underline-offset-2 ${quiet ? "hover:text-ink" : "text-sm text-brand"}`}
              onClick={() => onShowAudit({ label: "this message", actionIds: audited })}
            >
              View audit
            </button>
          )}
        </div>
      )}

      {message.prompt && (
        <PromptCard
          key={message.prompt.answer}
          prompt={message.prompt}
          mine={message.prompt.for_member === me.member_id}
          nameOf={nameOf}
          onAnswer={(value) => onAnswer(message, value)}
        />
      )}
      {!fromMember && !message.prompt && (
        <RateAnswer onRate={(rating) => onRate(message.message_id, rating)} />
      )}
      {message.delivery === "sending" && <p className="text-xs text-muted">Sending…</p>}
      {message.delivery === "failed" && (
        <div className="mt-2 flex max-w-prose flex-wrap items-center gap-2">
          <Problem>{message.problem}</Problem>
          <Button onClick={() => void onResend(message)}>Send again</Button>
        </div>
      )}
    </>
  );

  if (quiet) {
    return (
      <LogEntry sentAt={message.sent_at}>
        {fromMember ? (
          <p className="whitespace-pre-wrap">
            <span className="font-medium text-ink">{author}:</span> {message.text}
          </p>
        ) : (
          <>
            {(message.reply_to || message.visible_to) && (
              <p className="font-medium">
                To {forMe || message.visible_to === me.member_id ? "you" : nameOf(message.reply_to)}
                {message.visible_to && " (only you can see this)"}
              </p>
            )}
            <MessageText message={message} />
          </>
        )}
        {details}
      </LogEntry>
    );
  }
  return (
    <li className="flex gap-3">
      <span
        aria-hidden
        className={`mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-md text-xs font-semibold ${
          fromMember ? "bg-sunken text-ink" : "action text-on-brand"
        }`}
      >
        {fromMember ? author.slice(0, 2) : "SM"}
      </span>
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-baseline gap-x-2">
          <span className="font-semibold">{author}</span>
          {message.reply_to && (
            <span className={`text-sm ${forMe ? "font-medium text-brand" : "text-muted"}`}>
              to {forMe ? "you" : nameOf(message.reply_to)}
            </span>
          )}
          {message.visible_to && (
            <span className="rounded-sm bg-sunken px-1.5 text-xs font-medium text-muted">
              Only you can see this
            </span>
          )}
          <time dateTime={message.sent_at} className="text-xs text-muted">
            {timeOf(message.sent_at)}
          </time>
        </p>
        <div className="max-w-prose space-y-1.5 break-words">
          {fromMember ? (
            <p className="whitespace-pre-wrap">{message.text}</p>
          ) : (
            <MessageText message={message} />
          )}
        </div>
        {details}
      </div>
    </li>
  );
}

/** Thumbs up or down. The Scrum Master sees the counts and the answers rated down. */
function RateAnswer({ onRate }: { onRate: (rating: Rating) => Promise<unknown> }) {
  const [rating, setRating] = useState<Rating | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  async function rate(next: Rating) {
    setProblem(null);
    try {
      await onRate(next);
      setRating(next);
    } catch (error) {
      setProblem((error as Error).message);
    }
  }

  return (
    <div className="mt-1 flex items-center gap-1 text-xs text-muted">
      <span>{rating ? "Thanks for rating this." : "Was this helpful?"}</span>
      {(["up", "down"] as const).map((choice) => (
        <button
          key={choice}
          type="button"
          aria-pressed={rating === choice}
          aria-label={choice === "up" ? "Helpful" : "Not helpful"}
          onClick={() => void rate(choice)}
          className="rounded px-1.5 py-0.5 hover:bg-sunken aria-pressed:bg-brand-soft aria-pressed:text-brand"
        >
          {choice === "up" ? "👍" : "👎"}
        </button>
      ))}
      {problem && <span className="text-bad">{problem}</span>}
    </div>
  );
}

/** A whole message from the assistant: its paragraphs and lists. */
export function MessageText({ message }: { message: ChannelMessage }) {
  return blocks(message.text).map((block, index) =>
    block.kind === "list" ? (
      <ul key={index} className="list-disc space-y-0.5 pl-5">
        {block.items.map((item, number) => (
          <li key={number}>
            <Cited text={item} message={message} />
          </li>
        ))}
      </ul>
    ) : (
      <p key={index} className="whitespace-pre-wrap">
        <Cited text={block.text} message={message} />
      </p>
    ),
  );
}

/** Text from the assistant, with bold words and numbered links to its sources. */
function Cited({ text, message }: { text: string; message: ChannelMessage }) {
  return citedText(text, message.citations).map((part, index) =>
    "text" in part ? (
      boldParts(part.text).map((piece, at) =>
        at % 2 === 1 ? <strong key={`${index}-${at}`}>{piece}</strong> : piece,
      )
    ) : (
      <sup key={index} className="ml-0.5 font-medium text-brand">
        <a href={`#${message.message_id}-source-${part.source}`}>{part.source}</a>
      </sup>
    ),
  );
}

/** The documents and tickets that an answer is based on. */
function Sources({ message, quiet }: { message: ChannelMessage; quiet: boolean }) {
  return (
    <ol aria-label="Sources" className={`mt-1.5 max-w-prose space-y-0.5 text-muted ${quiet ? "" : "text-sm"}`}>
      {message.citations.map((citation, index) => (
        <li key={citation.source_id} id={`${message.message_id}-source-${index + 1}`}>
          <span className="font-medium text-brand">{index + 1}</span> {citation.title}{" "}
          <span className="font-mono text-xs">({citation.source_id})</span>
        </li>
      ))}
    </ol>
  );
}

const RESULTS: Record<JiraWriteResult["outcome"], { tone: Tone; label: string }> = {
  started: { tone: "plain", label: "started" },
  succeeded: { tone: "good", label: "done" },
  denied: { tone: "warn", label: "not allowed" },
  failed: { tone: "bad", label: "failed" },
};

function ResultTag({ result }: { result: JiraWriteResult }) {
  const { tone, label } = RESULTS[result.outcome];
  return (
    <Tag tone={tone}>
      {result.issue_key} {label}
      {result.policy && `, ${result.policy.clause_id}`}
    </Tag>
  );
}

interface PromptProps {
  prompt: Prompt;
  mine: boolean;
  nameOf: (id: string | null) => string;
  onAnswer: (value: string) => Promise<void>;
}

/** A question from the assistant. Only the person it is for can answer. */
function PromptCard({ prompt, mine, nameOf, onAnswer }: PromptProps) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function choose(value: string) {
    setBusy(true);
    setProblem(null);
    try {
      await onAnswer(value);
    } catch (error) {
      setProblem((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (prompt.answer) {
    const chosen = prompt.options.find((option) => option.value === prompt.answer);
    const outcome = { expired: "Expired", cancelled: "Dropped" }[prompt.answer];
    return (
      <p className="mt-1 text-sm text-muted">
        {outcome ?? (chosen ? `Answered: ${chosen.label}` : "Answered")}
      </p>
    );
  }
  if (!mine) {
    return <p className="mt-1 text-sm text-muted">Waiting for {nameOf(prompt.for_member)}</p>;
  }
  return (
    <div className="mt-2 max-w-prose space-y-2 rounded-md border border-brand/40 bg-brand-soft p-3">
      {prompt.options.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {prompt.options.map((option) => (
            <Button key={option.value} disabled={busy} onClick={() => void choose(option.value)}>
              {option.label}
            </Button>
          ))}
        </div>
      ) : (
        <form
          className="flex gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (text.trim()) void choose(text.trim());
          }}
        >
          <input
            aria-label="Your answer"
            value={text}
            maxLength={4000}
            placeholder="Your answer, or “cancel” to drop this"
            onChange={(event) => setText(event.target.value)}
            className="min-w-0 flex-1 rounded-md border border-line bg-surface px-3 py-1.5 text-sm"
          />
          <Button type="submit" look="primary" disabled={busy || !text.trim()}>
            Answer
          </Button>
        </form>
      )}
      {busy && (
        <p role="status" className="text-sm text-muted">
          Working on it…
        </p>
      )}
      {problem && <Problem>{problem}</Problem>}
    </div>
  );
}
