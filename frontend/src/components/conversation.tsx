"use client";

import { useEffect, useRef, useState } from "react";
import type { ChannelKind, MemberSummary, TeamMember } from "@/contracts";
import { messageExamples } from "@/lib/examples";
import type { WorkspaceState } from "@/lib/use-workspace";
import { Log } from "./log";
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

export function Conversation({ channel, me, members, workspace, nameOf, onShowAudit }: Props) {
  const messages = workspace.messages[channel];
  const working = workspace.waiting[channel] > 0;
  const [text, setText] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const following = useRef(false); // Whether to keep the newest message in view.
  const [logOpen, setLogOpen] = useState(false);

  const anonymous = channel === "retrospective"; // Posts would show who wrote them.
  const reports = channel === "sprint_intelligence";

  useEffect(() => {
    // Those channels have a panel above their messages, which stays in view unless this person has
    // just asked something.
    if (anonymous || (reports && !following.current)) return;
    end.current?.scrollIntoView({ block: "end" });
    if (!working) following.current = false;
  }, [messages.length, working, anonymous, reports]);

  function submit() {
    const message = text.trim();
    if (!message) return;
    setText("");
    following.current = true;
    setLogOpen(true);
    void workspace.send(channel, message);
  }

  const examples =
    channel === "standup" ? messageExamples(me, members, workspace.board?.tickets ?? []) : [];

  // A question for this person must not stay folded away.
  const asksMe = messages.some(
    ({ prompt }) => prompt && !prompt.answer && prompt.for_member === me.member_id,
  );
  const items = messages.map((message) => (
    <MessageItem
      key={message.message_id}
      message={message}
      me={me}
      nameOf={nameOf}
      onAnswer={workspace.answer}
      onResend={workspace.resend}
      onShowAudit={onShowAudit}
      onRate={workspace.api.rate}
      quiet={reports}
    />
  ));

  return (
    <>
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4 lg:px-6">
        {anonymous && (
          <RetroPanel
            me={me}
            members={members}
            workspace={workspace}
            nameOf={nameOf}
            onShowAudit={onShowAudit}
          />
        )}
        {reports && (
          <div className="mb-6">
            <SprintReportPanel me={me} workspace={workspace} nameOf={nameOf} />
          </div>
        )}
        {reports && (
          <Log
            count={messages.length}
            open={logOpen || asksMe}
            onToggle={setLogOpen}
          >
            {items}
          </Log>
        )}
        {channel === "standup" &&
          (messages.length > 0 ? (
            <ol aria-label="Messages" aria-live="polite" className="space-y-4">
              {items}
            </ol>
          ) : (
            workspace.loaded && (
              <p className="py-12 text-center text-muted">
                Nothing here yet. The Scrum Master opens the stand-up, and anyone can ask for a
                meeting.
              </p>
            )
          ))}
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
