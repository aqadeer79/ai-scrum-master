"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  ActivityEvent,
  BoardView,
  ChannelKind,
  ChannelMessage,
  OperatorAlert,
  Retrospective,
  SignedIn,
  SprintReport,
  Standup,
  StreamEvent,
} from "@/contracts";
import { type Api, ApiError, createApi } from "./api";
import { type LocalMessage, draftMessage, mergeMessages, reloadMessages } from "./messages";

const CHANNELS: ChannelKind[] = ["standup", "retrospective", "sprint_intelligence"];
const KEPT_EVENTS = 300;
const RETRY_MS = 2000;
// Jira cannot tell an app on this machine about a change, so look for changes regularly.
const BOARD_REFRESH_MS = 60_000;

type Messages = Record<ChannelKind, LocalMessage[]>;

export interface WorkspaceState {
  api: Api;
  live: boolean;
  /** False until the first load has finished. */
  loaded: boolean;
  messages: Messages;
  activity: ActivityEvent[];
  standup: Standup | null;
  /** The latest retrospectives, newest first. */
  retros: Retrospective[];
  /** The newest report of each sprint that was looked at, by sprint ID. Null if it has none. */
  reports: Record<string, SprintReport | null>;
  /** The sprint whose report is being written. Kept here, so that it survives a change of channel. */
  writing: string | null;
  /** How many of our messages are waiting for a reply, by channel. */
  waiting: Record<ChannelKind, number>;
  /** Failed scheduled jobs. Only the Scrum Master sees them. */
  alerts: OperatorAlert[];
  board: BoardView | null;
  boardProblem: string | null;
  /** Changes whenever something may have been audited. */
  version: number;
  send: (channel: ChannelKind, text: string) => Promise<void>;
  resend: (message: LocalMessage) => Promise<void>;
  answer: (message: ChannelMessage, value: string) => Promise<void>;
  refresh: () => Promise<void>;
  /** `sprintId` is empty if Jira has no running sprint. */
  loadReport: (sprintId: string) => Promise<void>;
  writeReport: (sprintId: string) => Promise<void>;
}

/** Keeps everything on screen up to date while someone is signed in. */
export function useWorkspace(session: SignedIn, onExpired: () => void): WorkspaceState {
  const api = useMemo(() => createApi(session.token), [session.token]);
  const [live, setLive] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [messages, setMessages] = useState<Messages>({
    standup: [],
    retrospective: [],
    sprint_intelligence: [],
  });
  // Counted here, because the stream sends our message back, without its delivery state, long
  // before the reply.
  const [waiting, setWaiting] = useState<Record<ChannelKind, number>>({
    standup: 0,
    retrospective: 0,
    sprint_intelligence: 0,
  });
  const [activity, setActivity] = useState<ActivityEvent[]>([]);
  const [standup, setStandup] = useState<Standup | null>(null);
  const [retros, setRetros] = useState<Retrospective[]>([]);
  const [reports, setReports] = useState<Record<string, SprintReport | null>>({});
  const [writing, setWriting] = useState<string | null>(null);
  const [alerts, setAlerts] = useState<OperatorAlert[]>([]);
  const [board, setBoard] = useState<BoardView | null>(null);
  const [boardProblem, setBoardProblem] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const pending = useRef<ReturnType<typeof setTimeout> | null>(null);

  const add = useCallback((channel: ChannelKind, incoming: LocalMessage[]) => {
    setMessages((all) => ({ ...all, [channel]: mergeMessages(all[channel], incoming) }));
  }, []);

  const refresh = useCallback(async () => {
    const { team_id: teamId, role } = session.member;
    const [nextStandup, nextBoard, nextRetros, nextAlerts] = await Promise.allSettled([
      api.standup(),
      api.board(),
      api.retros(),
      role === "scrum_master" ? api.alerts(teamId) : Promise.resolve([]),
    ]);
    if (nextAlerts.status === "fulfilled") setAlerts(nextAlerts.value);
    if (nextStandup.status === "fulfilled") setStandup(nextStandup.value);
    if (nextRetros.status === "fulfilled") setRetros(nextRetros.value);
    if (nextBoard.status === "fulfilled") {
      setBoard(nextBoard.value);
      setBoardProblem(null);
    } else {
      setBoardProblem(String((nextBoard.reason as Error).message));
    }
    setVersion((value) => value + 1);
  }, [api, session.member]);

  const refreshSoon = useCallback(() => {
    if (pending.current) clearTimeout(pending.current);
    pending.current = setTimeout(() => void refresh(), 300);
  }, [refresh]);

  useEffect(() => {
    const stop = new AbortController();

    async function load() {
      const [events, ...stored] = await Promise.all([
        api.activity(),
        ...CHANNELS.map((channel) => api.messages(channel)),
      ]);
      if (stop.signal.aborted) return;
      setActivity(events);
      setMessages((all) => {
        const next = { ...all };
        CHANNELS.forEach((channel, index) => {
          next[channel] = reloadMessages(all[channel], stored[index] ?? []);
        });
        return next;
      });
      await refresh();
      setLoaded(true);
    }

    function receive({ activity: event, message, refresh: changed }: StreamEvent) {
      if (event) setActivity((events) => [...events, event].slice(-KEPT_EVENTS));
      if (changed) refreshSoon();
      if (message) {
        add(message.channel, [message]);
        if (message.sender !== "member") refreshSoon();
      }
    }

    async function follow() {
      while (!stop.signal.aborted) {
        try {
          // Load after connecting, so that nothing falls into the gap between the two.
          await api.listen(
            () => {
              setLive(true);
              load().catch(() => setLive(false));
            },
            receive,
            stop.signal,
          );
        } catch (error) {
          if (error instanceof ApiError && error.status === 401) {
            onExpired();
            return;
          }
        }
        if (stop.signal.aborted) return;
        setLive(false);
        await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
      }
    }

    void follow();
    const board = setInterval(() => {
      if (!document.hidden) void refresh();
    }, BOARD_REFRESH_MS);
    return () => {
      stop.abort();
      clearInterval(board);
      if (pending.current) clearTimeout(pending.current);
    };
  }, [api, add, refresh, refreshSoon, onExpired]);

  const deliver = useCallback(
    async (message: LocalMessage) => {
      const count = (change: number) =>
        setWaiting((all) => ({ ...all, [message.channel]: all[message.channel] + change }));
      add(message.channel, [{ ...message, delivery: "sending", problem: undefined }]);
      count(1);
      try {
        // The same ID goes out each time, so sending again never does the work twice.
        add(message.channel, await api.send(message.channel, message.message_id, message.text));
        refreshSoon();
      } catch (error) {
        const problem = (error as Error).message;
        add(message.channel, [{ ...message, delivery: "failed", problem }]);
      } finally {
        count(-1);
      }
    },
    [api, add, refreshSoon],
  );

  const send = useCallback(
    (channel: ChannelKind, text: string) => deliver(draftMessage(session.member, channel, text)),
    [deliver, session.member],
  );

  const teamId = session.member.team_id;
  const loadReport = useCallback(
    async (sprintId: string) => {
      const found = await api.latestReport(teamId, sprintId || null);
      setReports((all) => ({ ...all, [sprintId]: found }));
    },
    [api, teamId],
  );

  const writeReport = useCallback(
    async (sprintId: string) => {
      setWriting(sprintId);
      try {
        const written = await api.writeReport(teamId, sprintId || null);
        setReports((all) => ({ ...all, [sprintId]: written }));
      } finally {
        setWriting(null);
      }
      refreshSoon();
    },
    [api, teamId, refreshSoon],
  );

  const answer = useCallback(
    async (message: ChannelMessage, value: string) => {
      const prompt = message.prompt!;
      add(message.channel, await api.answer(prompt.prompt_id, value));
      refreshSoon();
    },
    [api, add, refreshSoon],
  );

  return {
    api,
    live,
    loaded,
    messages,
    waiting,
    activity,
    standup,
    retros,
    reports,
    writing,
    alerts,
    board,
    boardProblem,
    version,
    send,
    resend: deliver,
    answer,
    refresh,
    loadReport,
    writeReport,
  };
}
