"use client";

import { useEffect, useState } from "react";
import type {
  RunStatus,
  ScheduledJob,
  ScheduleEntry,
  TeamMember,
  TeamSettings,
} from "@/contracts";
import { dayAndTime } from "@/lib/format";
import { DURATIONS } from "@/lib/retro";
import { JOB_TITLES, WEEKDAYS, describeRun, fromInput, toInput, toggleDay } from "@/lib/schedule";
import type { WorkspaceState } from "@/lib/use-workspace";
import { Button, Problem, Tag, type Tone } from "./ui";

const TONES: Record<RunStatus, Tone> = {
  started: "plain",
  succeeded: "good",
  skipped: "plain",
  failed: "bad",
};

interface Props {
  me: TeamMember;
  workspace: WorkspaceState;
}

/** What runs on its own, when it runs next, and how it went last time. */
export function SchedulePanel({ me, workspace }: Props) {
  const { api, alerts, version, refresh } = workspace;
  const [entries, setEntries] = useState<ScheduleEntry[] | null>(null);
  const [settings, setSettings] = useState<TeamSettings | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const isLead = me.role === "scrum_master";

  useEffect(() => {
    let current = true;
    Promise.all([api.schedule(me.team_id), api.teamSettings(me.team_id)]).then(
      ([nextEntries, nextSettings]) => {
        if (!current) return;
        setEntries(nextEntries);
        setSettings((shown) => shown ?? nextSettings);
      },
      (error: Error) => current && setProblem(error.message),
    );
    return () => {
      current = false;
    };
  }, [api, me.team_id, version]);

  async function act(name: string, action: () => Promise<unknown>) {
    setBusy(name);
    setProblem(null);
    setSaved(false);
    try {
      await action();
      await refresh();
      return true;
    } catch (error) {
      setProblem((error as Error).message);
      return false;
    } finally {
      setBusy(null);
    }
  }

  async function save() {
    if (!settings) return;
    const stored = await act("save", async () =>
      setSettings(await api.saveTeamSettings(me.team_id, settings)),
    );
    setSaved(stored === true);
  }

  const run = (job: ScheduledJob) => act(job, () => api.runJob(me.team_id, job));

  return (
    <div className="space-y-5">
      {problem && <Problem>{problem}</Problem>}

      {isLead && alerts.length > 0 && (
        <section aria-label="Alerts" className="space-y-2">
          {alerts.map((alert) => (
            <div key={alert.alert_id} role="alert" className="rounded-md bg-bad-soft p-3 text-sm">
              <p className="text-bad">{alert.text}</p>
              <div className="mt-2 flex items-center justify-between">
                <span className="text-xs text-muted">{dayAndTime(alert.raised_at)}</span>
                <Button
                  look="quiet"
                  disabled={busy !== null}
                  onClick={() => void act(alert.alert_id, () => api.clearAlert(alert.alert_id))}
                >
                  Clear
                </Button>
              </div>
            </div>
          ))}
        </section>
      )}

      <section aria-label="Scheduled work" className="space-y-3">
        {entries === null && <p className="text-sm text-muted">Loading…</p>}
        {entries?.map((entry) => (
          <article key={entry.job} className="space-y-1 rounded-md border border-line p-3">
            <header className="flex items-center gap-2">
              <h3 className="mr-auto text-sm font-semibold">{JOB_TITLES[entry.job]}</h3>
              {!entry.enabled && <Tag>Off</Tag>}
              {isLead && (
                <Button disabled={busy !== null} onClick={() => void run(entry.job)}>
                  {busy === entry.job ? "Running…" : "Run now"}
                </Button>
              )}
            </header>
            <p className="text-sm text-muted">{entry.description}</p>
            {entry.next_run_at ? (
              <p className="text-xs">Next: {dayAndTime(entry.next_run_at)}</p>
            ) : (
              entry.note && <p className="text-xs">{entry.note}</p>
            )}
            {entry.last_run && (
              <p className="flex items-start gap-2 text-xs">
                <Tag tone={TONES[entry.last_run.status]}>Last</Tag>
                <span>{describeRun(entry.last_run)}</span>
              </p>
            )}
          </article>
        ))}
      </section>

      {settings && (
        <section aria-label="Team settings" className="space-y-3">
          <h3 className="text-sm font-semibold">Settings</h3>
          <fieldset disabled={!isLead || busy !== null} className="space-y-3 text-sm">
            <Field label="Time zone">
              <input
                value={settings.timezone}
                onChange={(event) => setSettings({ ...settings, timezone: event.target.value })}
                className="w-full rounded-md border border-line bg-surface px-2 py-1"
              />
            </Field>
            <div>
              <span className="text-xs text-muted">Working days</span>
              <div className="mt-1 flex flex-wrap gap-2">
                {WEEKDAYS.map(({ day, label }) => (
                  <label key={day} className="flex items-center gap-1">
                    <input
                      type="checkbox"
                      checked={settings.working_days.includes(day)}
                      onChange={() =>
                        setSettings({
                          ...settings,
                          working_days: toggleDay(settings.working_days, day),
                        })
                      }
                    />
                    {label}
                  </label>
                ))}
              </div>
            </div>
            <Switch
              label="Open the stand-up"
              on={settings.open_standups}
              onChange={(open_standups) => setSettings({ ...settings, open_standups })}
            >
              <TimeInput
                value={settings.standup_time}
                onChange={(standup_time) => setSettings({ ...settings, standup_time })}
              />
              <span>for</span>
              <input
                type="number"
                min={1}
                max={240}
                value={settings.standup_window_minutes}
                onChange={(event) =>
                  setSettings({ ...settings, standup_window_minutes: Number(event.target.value) })
                }
                className="w-16 rounded-md border border-line bg-surface px-2 py-1"
              />
              <span>minutes</span>
            </Switch>
            <p className="text-xs text-muted">On the last working day of each sprint:</p>
            <Switch
              label="Open the retrospective"
              on={settings.open_retros}
              onChange={(open_retros) => setSettings({ ...settings, open_retros })}
            >
              <TimeInput
                value={settings.retro_time}
                onChange={(retro_time) => setSettings({ ...settings, retro_time })}
              />
              <span>for</span>
              <select
                value={settings.retro_window_minutes}
                onChange={(event) =>
                  setSettings({ ...settings, retro_window_minutes: Number(event.target.value) })
                }
                className="rounded-md border border-line bg-surface px-2 py-1"
              >
                {DURATIONS.map((choice) => (
                  <option key={choice.minutes} value={choice.minutes}>
                    {choice.label}
                  </option>
                ))}
              </select>
            </Switch>
            <Switch
              label="Write the sprint report"
              on={settings.write_reports}
              onChange={(write_reports) => setSettings({ ...settings, write_reports })}
            >
              <TimeInput
                value={settings.report_time}
                onChange={(report_time) => setSettings({ ...settings, report_time })}
              />
            </Switch>
          </fieldset>
          {isLead ? (
            <div className="flex items-center gap-3">
              <Button look="primary" disabled={busy !== null} onClick={() => void save()}>
                {busy === "save" ? "Saving…" : "Save"}
              </Button>
              {saved && <span className="text-xs text-muted">Saved. The schedule uses it now.</span>}
            </div>
          ) : (
            <p className="text-xs text-muted">Only the Scrum Master can change these.</p>
          )}
        </section>
      )}
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="text-xs text-muted">{label}</span>
      {children}
    </label>
  );
}

function Switch(props: {
  label: string;
  on: boolean;
  onChange: (on: boolean) => void;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <label className="flex items-center gap-1 font-medium">
        <input
          type="checkbox"
          checked={props.on}
          onChange={(event) => props.onChange(event.target.checked)}
        />
        {props.label}
      </label>
      {props.on && <span className="flex items-center gap-2">at {props.children}</span>}
    </div>
  );
}

function TimeInput({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <input
      type="time"
      value={toInput(value)}
      onChange={(event) => onChange(fromInput(event.target.value))}
      className="rounded-md border border-line bg-surface px-2 py-1"
    />
  );
}
