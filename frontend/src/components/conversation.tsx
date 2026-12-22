"use client";

import { useEffect, useRef, useState } from "react";
import type { ChannelKind, MemberSummary, TeamMember } from "@/contracts";
import type { WorkspaceState } from "@/lib/use-workspace";
import { MessageItem } from "./message-item";
import { RetroPanel } from "./retro-panel";
import { SprintReportPanel } from "./sprint-report-panel";
import { Button } from "./ui";
import type { AuditFilter } from "./workspace";

interface Props {
  channel: ChannelKind;
  me: TeamMember;
  members: MemberSummary[];
  workspace: WorkspaceState;
  nameOf: (id: string | null) => string;
  onShowAudit: (filter: AuditFilter) => void;
}

/** Starting points for a message. The person completes the parts in brackets. */
const EXAMPLES: Record<string, { label: string; text: string }[]> = {
  dev: [
    {
      label: "Ready for test",
      text: "SCRUM-101 is ready for test. MR: https://git.example.com/mr/7, build 1.4.2, testing notes: checked guest and signed-in checkout",
    },
    {
      label: "Blocked",
      text: "SCRUM-101 is blocked by missing sandbox keys. Impact: checkout cannot be tested. Dependency: the payment provider. Owner: Omar",
    },
  ],
  qa: [
    { label: "Start testing", text: "I am testing SCRUM-96 now. Environment: staging" },
    { label: "QA passed", text: "SCRUM-98 passed QA, ready to showcase" },
  ],
  pdm: [],
  scrum_master: [],
};
const MEETING = {
  label: "Meeting",
  text: "Schedule a 30 minute meeting with Sara tomorrow about the release plan. We will discuss the rollback steps",
};

export function Conversation({ channel, me, members, workspace, nameOf, onShowAudit }: Props) {
  const messages = workspace.messages[channel];
  const [text, setText] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);

  const anonymous = channel === "retrospective"; // Posts would show who wrote them.
  const reports = channel === "sprint_intelligence";

  useEffect(() => {
    // These channels have a panel above their messages, so it stays in view there.
    if (!anonymous && !reports) end.current?.scrollIntoView({ block: "end" });
  }, [messages.length, anonymous, reports]);

  function submit() {
    const message = text.trim();
    if (!message) return;
    setText("");
    void workspace.send(channel, message);
  }

  const working = messages.some((message) => message.delivery === "sending");
  const examples = channel === "standup" ? [...(EXAMPLES[me.role] ?? []), MEETING] : [];

  return (
    <>
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4 lg:px-6">
        {anonymous && (
          <div className="mb-6 border-b border-line pb-6">
            <RetroPanel me={me} members={members} workspace={workspace} nameOf={nameOf} />
          </div>
        )}
        {reports && (
          <div className="mb-6 border-b border-line pb-6">
            <SprintReportPanel me={me} workspace={workspace} nameOf={nameOf} />
          </div>
        )}
        {messages.length === 0 ? (
          workspace.loaded &&
          !anonymous && (
            <p className="py-12 text-center text-muted">
              {channel === "standup"
                ? "Nothing here yet. The Scrum Master opens the stand-up, and anyone can ask for a meeting."
                : "Nothing here yet. Ask for a report above, or ask a question about the sprint."}
            </p>
          )
        ) : (
          <ol aria-label="Messages" aria-live="polite" className="space-y-4">
            {messages.map((message) => (
              <MessageItem
                key={message.message_id}
                message={message}
                me={me}
                nameOf={nameOf}
                onAnswer={workspace.answer}
                onResend={workspace.resend}
                onShowAudit={onShowAudit}
                onRate={anonymous ? undefined : workspace.api.rate}
              />
            ))}
          </ol>
        )}
        {working && (
          <p role="status" className="mt-4 text-sm text-muted">
            The assistant is working on it…
          </p>
        )}
        <div ref={end} />
      </div>

      {!anonymous && (
        <form
          className="border-t border-line bg-surface p-3 lg:px-6 lg:py-4"
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          {examples.length > 0 && (
            <div className="mb-2 flex flex-wrap items-center gap-1.5">
              <span className="text-sm text-muted">Start from:</span>
              {examples.map((example) => (
                <Button
                  key={example.label}
                  className="px-2 py-0.5"
                  onClick={() => {
                    setText(example.text);
                    box.current?.focus();
                  }}
                >
                  {example.label}
                </Button>
              ))}
            </div>
          )}
          <div className="flex items-end gap-2">
            <label htmlFor="message" className="sr-only">
              Message
            </label>
            <textarea
              id="message"
              ref={box}
              rows={2}
              maxLength={4000}
              value={text}
              placeholder={
                channel === "standup" ? "Your update, blocker, or meeting request" : "Ask about the sprint"
              }
              onChange={(event) => setText(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  submit();
                }
              }}
              className="max-h-48 min-h-16 flex-1 resize-y rounded-md border border-line bg-canvas px-3 py-2"
            />
            <Button type="submit" look="primary" disabled={!text.trim()}>
              Send
            </Button>
          </div>
        </form>
      )}
    </>
  );
}
