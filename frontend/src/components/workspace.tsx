"use client";

import { useCallback, useMemo, useState } from "react";
import type { ChannelKind, MemberSummary, SignedIn } from "@/contracts";
import { ROLE_NAMES } from "@/lib/format";
import { useWorkspace } from "@/lib/use-workspace";
import { ActivityPanel } from "./activity-panel";
import { AuditPanel } from "./audit-panel";
import { BoardPanel } from "./board-panel";
import { QualityPanel } from "./quality-panel";
import { SchedulePanel } from "./schedule-panel";
import { Conversation } from "./conversation";
import { StandupBar } from "./standup-bar";
import { Button } from "./ui";

const CHANNELS: { kind: ChannelKind; name: string; about: string }[] = [
  { kind: "standup", name: "Stand-up and meetings", about: "Updates and scheduling" },
  { kind: "retrospective", name: "Retrospective", about: "Anonymous feedback" },
  { kind: "sprint_intelligence", name: "Sprint intelligence", about: "Reports and trends" },
];

const PANELS = {
  board: "Board",
  activity: "Activity",
  audit: "Audit",
  schedule: "Schedule",
  quality: "Quality",
} as const;
type PanelName = keyof typeof PANELS;
const MAIN_PANELS: PanelName[] = ["board", "schedule"];
// Needed less often, so they sit quietly below the panel.
const MORE_PANELS: PanelName[] = ["activity", "audit", "quality"];
// Only the Scrum Master sees the costs, the ratings, and the flagged answers.
const LEAD_ONLY: PanelName[] = ["quality"];

/** Which audit entries to show. */
export interface AuditFilter {
  label: string;
  target?: string;
  actionIds?: string[];
}

interface Props {
  session: SignedIn;
  members: MemberSummary[];
  onSwitch: (memberId: string) => Promise<void>;
  onSignOut: () => void;
}

export function Workspace({ session, members, onSwitch, onSignOut }: Props) {
  const me = session.member;
  const workspace = useWorkspace(session, onSignOut);
  const [channel, setChannel] = useState<ChannelKind>("standup");
  const [panel, setPanel] = useState<PanelName>("board");
  const [panelOpen, setPanelOpen] = useState(false);
  const [filter, setFilter] = useState<AuditFilter | null>(null);
  const names = useMemo(
    () => new Map(members.map((member) => [member.member_id, member.display_name])),
    [members],
  );
  const nameOf = useCallback((id: string | null) => (id && names.get(id)) || id || "", [names]);

  const showAudit = useCallback((next: AuditFilter) => {
    setFilter(next);
    setPanel("audit");
    setPanelOpen(true);
  }, []);

  const waiting = workspace.messages.standup.filter(
    ({ prompt }) =>
      prompt && !prompt.answer && prompt.for_member === me.member_id && prompt.kind !== "suggestion",
  ).length;

  return (
    <div className="grid h-dvh grid-cols-[minmax(0,1fr)] grid-rows-[auto_minmax(0,1fr)] lg:grid-cols-[15rem_minmax(0,1fr)_24rem] lg:grid-rows-[minmax(0,1fr)]">
      <aside className="night flex min-w-0 flex-wrap items-center gap-3 border-b border-line p-3 lg:flex-col lg:items-stretch lg:border-r lg:border-b-0 lg:p-4">
        <div className="mr-auto lg:mr-0">
          <h1 className="text-lg font-semibold">AI Scrum Master</h1>
          <p className="text-sm text-muted">
            <span
              aria-hidden
              className={`mr-1.5 inline-block size-2 rounded-full ${workspace.live ? "bg-good" : "bg-warn"}`}
            />
            {workspace.live ? "Live" : "Reconnecting…"}
          </p>
        </div>
        <nav aria-label="Channels" className="order-last w-full lg:order-none lg:mt-2">
          <ul className="flex gap-1 overflow-x-auto lg:flex-col">
            {CHANNELS.map(({ kind, name, about }) => (
              <li key={kind}>
                <button
                  type="button"
                  aria-current={channel === kind ? "page" : undefined}
                  onClick={() => setChannel(kind)}
                  className="w-full rounded-md px-3 py-2 text-left whitespace-nowrap hover:bg-sunken aria-[current=page]:bg-brand-soft aria-[current=page]:text-brand"
                >
                  <span className="flex items-center justify-between gap-2 text-sm font-medium">
                    {name}
                    {kind === "standup" && waiting > 0 && (
                      <span className="rounded-full bg-brand px-1.5 text-xs text-on-brand">
                        {waiting}
                        <span className="sr-only"> waiting for you</span>
                      </span>
                    )}
                  </span>
                  <span className="hidden text-xs text-muted lg:block">{about}</span>
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <div className="flex items-end gap-2 lg:mt-auto lg:flex-col lg:items-stretch">
          <label className="text-sm">
            <span className="hidden text-muted lg:block">Signed in as</span>
            <select
              aria-label="Signed in as"
              value={me.member_id}
              onChange={(event) => void onSwitch(event.target.value)}
              className="w-full rounded-md border border-line bg-surface px-2 py-1.5 lg:mt-1"
            >
              {members.map((member) => (
                <option key={member.member_id} value={member.member_id}>
                  {member.display_name} ({ROLE_NAMES[member.role]})
                </option>
              ))}
            </select>
          </label>
          <Button look="quiet" className="lg:hidden" onClick={() => setPanelOpen(!panelOpen)}>
            {panelOpen ? "Close panel" : "Open panel"}
          </Button>
        </div>
      </aside>

      <main className={`min-h-0 min-w-0 flex-col ${panelOpen ? "hidden lg:flex" : "flex"}`}>
        {channel === "standup" && <StandupBar me={me} workspace={workspace} nameOf={nameOf} />}
        <Conversation
          key={channel}
          channel={channel}
          me={me}
          members={members}
          workspace={workspace}
          nameOf={nameOf}
          onShowAudit={showAudit}
        />
      </main>

      <aside
        aria-label="Details"
        className={`min-h-0 min-w-0 flex-col border-line bg-surface lg:flex lg:border-l ${panelOpen ? "flex" : "hidden"}`}
      >
        <div role="tablist" aria-label="Details" className="flex border-b border-line px-2">
          {MAIN_PANELS.map((name) => (
            <PanelTab
              key={name}
              name={name}
              selected={panel === name}
              onSelect={setPanel}
              alerts={name === "schedule" ? workspace.alerts.length : 0}
              className="-mb-px border-b-2 border-transparent px-3 py-3 text-sm font-medium aria-selected:border-brand"
            />
          ))}
        </div>
        <div
          id="panel"
          role="tabpanel"
          aria-labelledby={`tab-${panel}`}
          className="min-h-0 flex-1 overflow-y-auto p-4"
        >
          {panel === "board" && (
            <BoardPanel me={me} workspace={workspace} nameOf={nameOf} onShowAudit={showAudit} />
          )}
          {panel === "activity" && <ActivityPanel events={workspace.activity} />}
          {panel === "schedule" && <SchedulePanel me={me} workspace={workspace} />}
          {panel === "quality" && me.role === "scrum_master" && (
            <QualityPanel workspace={workspace} />
          )}
          {panel === "audit" && (
            <AuditPanel
              workspace={workspace}
              nameOf={nameOf}
              filter={filter}
              onClear={() => setFilter(null)}
            />
          )}
        </div>
        <div
          role="tablist"
          aria-label="More details"
          className="flex justify-end gap-1 border-t border-line px-2 py-1"
        >
          {MORE_PANELS.filter(
            (name) => me.role === "scrum_master" || !LEAD_ONLY.includes(name),
          ).map((name) => (
            <PanelTab
              key={name}
              name={name}
              selected={panel === name}
              onSelect={setPanel}
              className="rounded-md px-2.5 py-1 text-xs aria-selected:bg-sunken"
            />
          ))}
        </div>
      </aside>
    </div>
  );
}

interface PanelTabProps {
  name: PanelName;
  selected: boolean;
  onSelect: (name: PanelName) => void;
  alerts?: number;
  className: string;
}

function PanelTab({ name, selected, onSelect, alerts = 0, className }: PanelTabProps) {
  return (
    <button
      type="button"
      role="tab"
      id={`tab-${name}`}
      aria-selected={selected}
      aria-controls="panel"
      onClick={() => onSelect(name)}
      className={`text-muted hover:text-ink aria-selected:text-ink ${className}`}
    >
      {PANELS[name]}
      {alerts > 0 && (
        <span className="ml-1 rounded-full bg-bad px-1.5 text-xs text-on-brand">{alerts}</span>
      )}
    </button>
  );
}
