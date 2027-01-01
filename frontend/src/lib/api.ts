import type {
  ActivityEvent,
  AnswerFeedback,
  AuditRecord,
  BoardView,
  ChannelKind,
  ChannelMessage,
  ConfirmActionRequest,
  EvidenceCaption,
  FeedbackReceipt,
  FeedbackSubmission,
  GoldenCase,
  JiraWriteResult,
  MemberSummary,
  OperationsReport,
  OperatorAlert,
  OverrideRequest,
  PromoteRequest,
  QualityReport,
  Rating,
  RetroToken,
  Retrospective,
  ScheduleEntry,
  ScheduledJob,
  ScheduledRun,
  SignedIn,
  SpanRecord,
  Sprint,
  SprintReport,
  Standup,
  StreamEvent,
  TeamSettings,
  TicketComment,
} from "@/contracts";
import { parseEvents } from "./stream";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, token: string | null, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(`/api${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, "The server cannot be reached. Check that it is running.");
  }
  if (!response.ok) throw new ApiError(response.status, await errorText(response));
  return (await response.json()) as T;
}

async function errorText(response: Response): Promise<string> {
  try {
    const { detail } = (await response.json()) as { detail?: unknown };
    if (typeof detail === "string") return detail;
  } catch {
    // Not JSON, so use the general message.
  }
  if (response.status === 422) return "The server did not accept that. Check what you entered.";
  return `The server answered with an error (${response.status}). Try again shortly.`;
}

export const listMembers = () => request<MemberSummary[]>("/members", null);

export const signIn = (memberId: string) =>
  request<SignedIn>("/session", null, {
    method: "POST",
    body: JSON.stringify({ member_id: memberId }),
  });

/**
 * Sends retrospective feedback without the session token, so the server cannot tell who sent it.
 * The single-use token proves only that the sender is on the team.
 */
export const sendFeedback = (retroId: string, body: FeedbackSubmission) =>
  request<FeedbackReceipt>(`/retros/${encodeURIComponent(retroId)}/feedback`, null, {
    method: "POST",
    body: JSON.stringify(body),
    credentials: "omit",
  });

/** Everything that someone who is signed in can do. */
export function createApi(token: string) {
  const get = <T>(path: string) => request<T>(path, token);
  const post = <T>(path: string, body?: object) =>
    request<T>(path, token, {
      method: "POST",
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  const put = <T>(path: string, body: object) =>
    request<T>(path, token, { method: "PUT", body: JSON.stringify(body) });
  const at = encodeURIComponent;

  return {
    messages: (channel: ChannelKind) => get<ChannelMessage[]>(`/channels/${channel}/messages`),
    send: (channel: ChannelKind, messageId: string, text: string) =>
      post<ChannelMessage[]>(`/channels/${channel}/messages`, { message_id: messageId, text }),
    answer: (promptId: string, value: string) =>
      post<ChannelMessage[]>(`/prompts/${at(promptId)}/answer`, { value }),

    standup: () => get<Standup | null>("/standups/current"),
    openStandup: (teamId: string) => post<Standup>(`/teams/${at(teamId)}/standups/run-now`),
    closeStandup: (standupId: string) => post<Standup>(`/standups/${at(standupId)}/close`),

    /** Newest first. */
    retros: () => get<Retrospective[]>("/retros"),
    openRetro: (teamId: string, minutes: number) =>
      post<Retrospective>(`/teams/${at(teamId)}/retros`, { minutes }),
    retroToken: (retroId: string) => post<RetroToken>(`/retros/${at(retroId)}/token`),
    closeRetro: (retroId: string) => post<Retrospective>(`/retros/${at(retroId)}/close`),
    confirmAction: (retroId: string, actionId: string, body: ConfirmActionRequest) =>
      post<Retrospective>(`/retros/${at(retroId)}/actions/${at(actionId)}/confirm`, body),
    dropAction: (retroId: string, actionId: string) =>
      post<Retrospective>(`/retros/${at(retroId)}/actions/${at(actionId)}/drop`),

    sprints: (teamId: string) => get<Sprint[]>(`/teams/${at(teamId)}/sprints`),
    /** A sprint's newest report, or null before its first one. Without a sprint, the team's. */
    async latestReport(teamId: string, sprintId: string | null): Promise<SprintReport | null> {
      const query = sprintId ? `?${new URLSearchParams({ sprint_id: sprintId })}` : "";
      try {
        return await get<SprintReport>(`/teams/${at(teamId)}/sprint-reports/latest${query}`);
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      }
    },
    writeReport: (teamId: string, sprintId: string | null) =>
      post<SprintReport>(`/teams/${at(teamId)}/sprint-reports`, { sprint_id: sprintId }),

    teamSettings: (teamId: string) => get<TeamSettings>(`/teams/${at(teamId)}/settings`),
    saveTeamSettings: (teamId: string, settings: TeamSettings) =>
      put<TeamSettings>(`/teams/${at(teamId)}/settings`, settings),
    schedule: (teamId: string) => get<ScheduleEntry[]>(`/teams/${at(teamId)}/schedule`),
    runJob: (teamId: string, job: ScheduledJob) =>
      post<ScheduledRun>(`/teams/${at(teamId)}/schedule/${at(job)}/run`),
    alerts: (teamId: string) => get<OperatorAlert[]>(`/teams/${at(teamId)}/alerts`),
    clearAlert: (alertId: string) => post<OperatorAlert>(`/alerts/${at(alertId)}/clear`),

    board: () => get<BoardView>("/board"),
    override: (issueKey: string, body: OverrideRequest) =>
      post<JiraWriteResult>(`/tickets/${at(issueKey)}/override`, body),
    attachScreenshot: (issueKey: string, requestId: string, file: File) => {
      // The server only accepts plain names, and the name does not matter otherwise.
      const name = file.name.replace(/[^\w. ()-]/g, "_").slice(-120) || "screenshot";
      const query = new URLSearchParams({ request_id: requestId, filename: name });
      return request<JiraWriteResult>(`/tickets/${at(issueKey)}/evidence?${query}`, token, {
        method: "POST",
        body: file,
      });
    },

    comments: (issueKey: string) => get<TicketComment[]>(`/tickets/${at(issueKey)}/comments`),
    captions: (issueKey: string) => get<EvidenceCaption[]>(`/tickets/${at(issueKey)}/captions`),

    audit: (filter: { target?: string; action_id?: string } = {}) =>
      get<AuditRecord[]>(`/audit?${new URLSearchParams(filter)}`),
    activity: () => get<ActivityEvent[]>("/activity"),

    rate: (messageId: string, rating: Rating) =>
      post<AnswerFeedback>(`/messages/${at(messageId)}/rating`, { rating }),
    operations: (days: number) => get<OperationsReport>(`/quality/operations?days=${days}`),
    quality: (days: number) => get<QualityReport>(`/quality/report?days=${days}`),
    runSpans: (runId: string) => get<SpanRecord[]>(`/quality/runs/${at(runId)}/spans`),
    promote: (answerId: string, body: PromoteRequest) =>
      post<GoldenCase>(`/quality/answers/${at(answerId)}/promote`, body),

    /** Calls `onOpen` once connected, then `onEvent` for each event until the stream ends. */
    async listen(onOpen: () => void, onEvent: (event: StreamEvent) => void, signal: AbortSignal) {
      const response = await fetch("/api/stream", {
        headers: { Authorization: `Bearer ${token}` },
        signal,
      });
      if (!response.ok || !response.body) throw new ApiError(response.status, "No live updates");
      onOpen();
      for await (const event of parseEvents<StreamEvent>(response.body)) onEvent(event);
    },
  };
}

export type Api = ReturnType<typeof createApi>;
