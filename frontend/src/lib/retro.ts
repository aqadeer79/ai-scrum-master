import type {
  ChannelMessage,
  FeedbackCategory,
  FeedbackReceipt,
  Retrospective,
} from "@/contracts";

export const CATEGORY_NAMES: Record<FeedbackCategory, string> = {
  went_well: "Went well",
  to_improve: "To improve",
  idea: "Idea",
};

export const MAX_ITEMS = 5;
export const MAX_CHARACTERS = 1000;

/** How long feedback is collected, in minutes. */
export const DURATIONS = [
  { label: "30 minutes", minutes: 30 },
  { label: "2 hours", minutes: 120 },
  { label: "1 day", minutes: 1440 },
  { label: "3 days", minutes: 4320 },
];

export function retroHeadline(retro: Retrospective | null): string {
  if (!retro) return "No retrospective yet";
  return {
    collecting: `Collecting feedback for ${retro.sprint_name}`,
    analysing: "Finding themes",
    reviewing: "Review the proposed actions",
    done: `Retrospective for ${retro.sprint_name} is finished`,
  }[retro.status];
}

/** The messages about one retrospective. `retros` is newest first. A message with no retrospective
 * in its ID belongs to the one that was the latest when it was sent. */
export function messagesOf<T extends ChannelMessage>(
  retro: Retrospective,
  retros: Retrospective[],
  messages: T[],
): T[] {
  return messages.filter((message) => {
    const owner =
      retros.find(({ retro_id }) => message.run_id?.startsWith(`retro-${retro_id}-`)) ??
      (message.run_id?.startsWith("retro-")
        ? undefined
        : retros.find(({ opened_at }) => Date.parse(opened_at) <= Date.parse(message.sent_at)));
    return owner?.retro_id === retro.retro_id;
  });
}

/** A date as the server expects it, `days` after `from`, in the browser's time zone. */
export function dateAfter(from: Date, days: number): string {
  const day = new Date(from.getFullYear(), from.getMonth(), from.getDate() + days);
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`;
}

/**
 * The single-use token lives only in this browser tab, so that a reload does not lose it. Sending
 * feedback spends it, and the server returns a new one for adding more. Kept per person, because the demo lets
 * people switch in the same tab; nothing here is ever sent to the server.
 */
export const feedbackState = {
  token: (retroId: string, memberId: string) =>
    storage()?.getItem(`retro-token:${retroId}:${memberId}`) ?? null,
  keepToken: (retroId: string, memberId: string, token: string) =>
    storage()?.setItem(`retro-token:${retroId}:${memberId}`, token),
  sent: (retroId: string, memberId: string) =>
    storage()?.getItem(`retro-sent:${retroId}:${memberId}`) === "yes",
  forgetToken: (retroId: string, memberId: string) =>
    storage()?.removeItem(`retro-token:${retroId}:${memberId}`),
  markSent(retroId: string, memberId: string, nextToken: string | null) {
    if (nextToken) feedbackState.keepToken(retroId, memberId, nextToken);
    else feedbackState.forgetToken(retroId, memberId);
    storage()?.setItem(`retro-sent:${retroId}:${memberId}`, "yes");
  },
};

interface Feedback {
  retroId: string;
  memberId: string;
  /** The last try got no answer, so it may have been saved. */
  unsure: boolean;
  newToken: () => Promise<string>;
  send: (token: string) => Promise<FeedbackReceipt>;
}

/** Send feedback with the kept token, or with a new one if that no longer works. */
export async function submitFeedback(feedback: Feedback): Promise<void> {
  const { retroId, memberId, unsure, newToken, send } = feedback;
  const kept = feedbackState.token(retroId, memberId);

  async function withNewToken() {
    const token = await newToken();
    feedbackState.keepToken(retroId, memberId, token);
    return send(token);
  }

  let next: string | null;
  try {
    next = (await (kept ? send(kept) : withNewToken())).next_token;
  } catch (error) {
    if (!kept || !/^This token cannot be used/.test((error as Error).message)) throw error;
    // A token is spent only when feedback is saved, so the last try worked after all.
    next = unsure ? null : (await withNewToken()).next_token;
  }
  feedbackState.markSent(retroId, memberId, next);
}

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.sessionStorage;
  } catch {
    return null; // Blocked by the browser's settings.
  }
}
