// Generated from backend/src/scrum_master/contracts. Do not edit.
// Regenerate: cd backend && uv run python -m scrum_master.contracts.typescript

export type JsonValue =
  | string
  | number
  | boolean
  | null
  | JsonValue[]
  | { [key: string]: JsonValue };

export type ActionKind = "update_evidence" | "transition" | "override_transition" | "flag_blocker" | "clear_blocker" | "add_comment";

export interface AnonymousFeedback {
  feedback_id: string;
  retro_id: string;
  category: FeedbackCategory;
  text: string;
}

export interface AnswerFeedback {
  feedback_id: string;
  message_id: string;
  member_id: string;
  rating: Rating;
  comment: string;
  created_at: string;
}

export type AuditOutcome = "started" | "succeeded" | "denied" | "failed";

export interface AuditRecord {
  audit_id: string;
  action_id: string;
  occurred_at: string;
  requested_by: string;
  action: string;
  target: string;
  inputs: Record<string, JsonValue>;
  policy: PolicyResult | null;
  before: Record<string, JsonValue> | null;
  after: Record<string, JsonValue> | null;
  outcome: AuditOutcome;
  error: string | null;
  corrects_action_id: string | null;
}

export interface Blocker {
  description: string;
  impact: string;
  dependency: string;
  desired_owner: string;
}

export type ChannelKind = "standup" | "retrospective" | "sprint_intelligence";

export interface ChannelMessage {
  message_id: string;
  team_id: string;
  channel: ChannelKind;
  sender: SenderKind;
  member_id: string | null;
  text: string;
  attachment_ids: Array<string>;
  sent_at: string;
}

export interface CommitmentMetrics {
  committed_points: number;
  added_points: number;
  completed_points: number;
  spillover_issue_keys: Array<string>;
}

export interface DefectMetrics {
  created: number;
  resolved: number;
  reopened: number;
  open_blocking: number;
}

export type EvidenceItem = "assignee" | "work_start_note" | "merge_request_url" | "build_version" | "testing_notes" | "qa_owner" | "test_environment" | "qa_passed" | "evidence_attached" | "no_open_blocking_defect" | "pdm_approval" | "deployed_version" | "release_confirmation";

export type FeedbackCategory = "went_well" | "to_improve" | "idea";

export type GuardrailAction = "allow" | "redact" | "block" | "escalate";

export type GuardrailStage = "input" | "output" | "tool" | "loop";

export interface GuardrailVerdict {
  stage: GuardrailStage;
  rail: string;
  action: GuardrailAction;
  categories: Array<string>;
  reason: string;
}

export interface MeetingRequest {
  request_id: string;
  team_id: string;
  requested_by: string;
  participant_ids: Array<string>;
  distribution_list: string | null;
  duration_minutes: number;
  purpose: string;
  description: string;
  window: TimeSlot;
  status: MeetingStatus;
  candidate_slots: Array<TimeSlot>;
  selected_slot: TimeSlot | null;
  created_at: string;
}

export type MeetingStatus = "awaiting_selection" | "no_common_slot" | "booked" | "cancelled";

export interface ModelCallRecord {
  call_id: string;
  run_id: string;
  task: string;
  tier: ModelTier;
  model: string;
  input_tokens: number;
  output_tokens: number;
  latency_ms: number;
  cost_usd: number;
  cache_hit: boolean;
  fallback_from: string | null;
  error: string | null;
  called_at: string;
}

export type ModelTier = "guard" | "local" | "fast" | "frontier";

export type PolicyDecision = "allowed" | "denied";

export interface PolicyResult {
  decision: PolicyDecision;
  policy_version: string;
  clause_id: string;
  clause_text: string;
  missing_evidence: Array<EvidenceItem>;
  reason: string;
}

export interface ProposedAction {
  action_id: string;
  kind: ActionKind;
  issue_key: string;
  requested_by: string;
  target_status: TicketStatus | null;
  evidence: TicketEvidence | null;
  blocker: Blocker | null;
  note: string | null;
}

export type QaResult = "passed" | "failed";

export type Rating = "up" | "down";

export interface RetroActionItem {
  summary: string;
  owner_id: string | null;
  target_date: string | null;
  confirmed: boolean;
}

export interface RetroTheme {
  title: string;
  summary: string;
  category: FeedbackCategory;
}

export interface Retrospective {
  retro_id: string;
  team_id: string;
  sprint_id: string;
  themes: Array<RetroTheme>;
  action_items: Array<RetroActionItem>;
}

export type Role = "dev" | "qa" | "pdm" | "scrum_master";

export type SenderKind = "member" | "assistant" | "system";

export interface Sprint {
  sprint_id: string;
  team_id: string;
  name: string;
  state: SprintState;
  start_date: string;
  end_date: string;
  goal: string;
}

export interface SprintReport {
  report_id: string;
  team_id: string;
  sprint_id: string;
  velocity: Array<SprintVelocity>;
  commitment: CommitmentMetrics;
  defects: DefectMetrics;
  workload: Array<WorkloadShare>;
  narrative: string;
  risks: Array<string>;
  generated_at: string;
}

export type SprintState = "future" | "active" | "closed";

export interface SprintVelocity {
  sprint_id: string;
  completed_points: number;
}

export interface TeamConfig {
  team_id: string;
  name: string;
  timezone: string;
  standup_time: string;
  standup_window_minutes: number;
  working_days: Array<Weekday>;
}

export interface TeamMember {
  member_id: string;
  team_id: string;
  display_name: string;
  email: string;
  role: Role;
  jira_account_id: string | null;
}

export interface Ticket {
  issue_key: string;
  sprint_id: string;
  type: TicketType;
  summary: string;
  description: string;
  status: TicketStatus;
  assignee_id: string | null;
  story_points: number | null;
  evidence: TicketEvidence;
  blocker: Blocker | null;
  blocker_resolution: string | null;
  blocked_by_defects: Array<string>;
}

export interface TicketEvidence {
  work_start_note: string | null;
  merge_request_url: string | null;
  build_version: string | null;
  testing_notes: string | null;
  qa_owner: string | null;
  test_environment: string | null;
  qa_result: QaResult | null;
  attachment_ids: Array<string>;
  deployed_version: string | null;
  release_confirmation: string | null;
}

export type TicketStatus = "To Do" | "In Development" | "Ready for Test" | "In Test" | "Ready to Showcase" | "Ready to Release" | "Done";

export type TicketType = "story" | "task" | "defect";

export interface TicketUpdate {
  update_id: string;
  standup_id: string;
  member_id: string;
  issue_key: string;
  progress: string;
  intended_status: TicketStatus | null;
  evidence: TicketEvidence;
  blocker: Blocker | null;
  notes: string;
  submitted_at: string;
}

export interface TimeSlot {
  start: string;
  end: string;
}

export interface TransitionGate {
  clause_id: string;
  clause_text: string;
  from_status: TicketStatus;
  to_status: TicketStatus;
  allowed_roles: Array<Role>;
  required_evidence: Array<EvidenceItem>;
}

export interface TransitionPolicy {
  version: string;
  gates: Array<TransitionGate>;
}

export type Weekday = "mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun";

export interface WorkloadShare {
  member_id: string;
  assigned_points: number;
}
