// Generated from backend/src/scrum_master/contracts. Do not edit.
// Regenerate: cd backend && uv run python -m scrum_master.contracts.typescript

export type JsonValue =
  | string
  | number
  | boolean
  | null
  | JsonValue[]
  | { [key: string]: JsonValue };

export interface Absence {
  member_id: string;
  first_day: string;
  last_day: string;
  declared_at: string;
}

export type ActionKind = "update_evidence" | "transition" | "override_transition" | "flag_blocker" | "clear_blocker" | "add_comment";

export type ActionStatus = "proposed" | "created" | "dropped" | "failed";

export interface ActivityEvent {
  event_id: string;
  run_id: string;
  kind: ActivityKind;
  name: string;
  status: ActivityStatus;
  detail: string;
  duration_ms: number | null;
  occurred_at: string;
}

export type ActivityKind = "run" | "step" | "agent" | "tool" | "model" | "guardrail";

export type ActivityStatus = "ok" | "waiting" | "denied" | "failed";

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

export interface AnswerRequest {
  value: string;
}

export interface AnswerScore {
  question_id: string;
  team_id: string;
  score: number;
  claims: number;
  unsupported: Array<string>;
  model: string;
  judged_at: string;
}

export interface AttachmentContent {
  attachment: TicketAttachment;
  content_base64: string;
}

export type Attendance = "responded" | "excused" | "missing";

export interface Attendee {
  member_id: string;
  attendance: Attendance;
  note: string;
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

export interface BoardView {
  sprint: Sprint;
  tickets: Array<Ticket>;
}

export type CaptionStatus = "written" | "withheld" | "unavailable";

export type ChangeField = "status" | "sprint" | "story_points" | "assignee" | "flagged";

export type ChannelKind = "standup" | "retrospective" | "sprint_intelligence";

export interface ChannelMessage {
  message_id: string;
  team_id: string;
  channel: ChannelKind;
  sender: SenderKind;
  member_id: string | null;
  text: string;
  attachment_ids: Array<string>;
  reply_to: string | null;
  visible_to: string | null;
  run_id: string | null;
  answers: string | null;
  session_id: string | null;
  prompt: Prompt | null;
  outcomes: Array<TicketOutcome>;
  citations: Array<Citation>;
  audit_ids: Array<string>;
  sent_at: string;
}

export interface Citation {
  source_id: string;
  title: string;
}

export interface CommitmentMetrics {
  committed: Array<string>;
  committed_points: number | null;
  completed_committed: Array<string>;
  completed_committed_points: number | null;
  completion_percent: number | null;
  added: Array<string>;
  added_points: number | null;
  removed: Array<string>;
  unfinished: Array<string>;
  unfinished_points: number | null;
  not_started: Array<string>;
  open_blockers: Array<string>;
  unestimated: Array<string>;
}

export interface ConfirmActionRequest {
  owner_id: string;
  target_date: string;
  summary: string | null;
}

export interface Confirmation {
  confirmation_id: string;
  kind: ConfirmationKind;
  target: string;
  confirmed_by: string;
  created_at: string;
  used_at: string | null;
}

export type ConfirmationKind = "pdm_approval" | "blocker_resolved" | "action_item";

export interface DefectMetrics {
  in_sprint: Array<string>;
  raised_during_sprint: Array<string>;
  resolved: Array<string>;
  reopened: Array<string>;
  open: Array<string>;
  blocking: Record<string, Array<string>>;
}

export interface EvalRun {
  run_id: string;
  mode: string;
  passed: boolean;
  finished_at: string;
  summary: Record<string, JsonValue>;
}

export interface EvidenceCaption {
  caption_id: string;
  issue_key: string;
  attachment_id: string;
  filename: string;
  requested_by: string;
  status: CaptionStatus;
  caption: ScreenshotCaption | null;
  model: string | null;
  note: string;
  advisory: boolean;
  created_at: string;
}

export type EvidenceItem = "assignee" | "work_start_note" | "merge_request_url" | "build_version" | "testing_notes" | "qa_owner" | "test_environment" | "qa_passed" | "evidence_attached" | "no_open_blocking_defect" | "pdm_approval" | "deployed_version" | "release_confirmation";

export type FeedbackCategory = "went_well" | "to_improve" | "idea";

export interface FeedbackItem {
  category: FeedbackCategory;
  text: string;
}

export interface FeedbackReceipt {
  accepted: number;
  next_token: string;
}

export interface FeedbackSubmission {
  token: string;
  items: Array<FeedbackItem>;
}

export type FlagReason = "rated_down" | "low_faithfulness";

export interface FlaggedAnswer {
  answer_id: string;
  question_id: string;
  question: string;
  answer: string;
  asked_by_role: Role;
  reasons: Array<FlagReason>;
  faithfulness: number | null;
  rated_down: number;
  promoted: boolean;
  answered_at: string;
}

export type GeneralRule = "registered_member" | "next_status_only" | "assigned_work" | "evidence_ownership" | "pdm_approval" | "override" | "blocker" | "action_item" | "evidence_file" | "demo_reset" | "meeting";

export interface GoldenCase {
  case_id: string;
  answer_id: string;
  question: string;
  role: Role;
  passages: Array<string>;
  answer: string;
  promoted_by: string;
  promoted_at: string;
  exported_at: string | null;
}

export type GuardrailAction = "allow" | "skip" | "redact" | "block" | "escalate";

export interface GuardrailCount {
  rail: string;
  category: string;
  blocks: number;
}

export type GuardrailStage = "input" | "output" | "tool" | "loop";

export interface GuardrailVerdict {
  stage: GuardrailStage;
  rail: string;
  action: GuardrailAction;
  categories: Array<string>;
  reason: string;
}

export interface JiraWriteResult {
  tool: string;
  outcome: AuditOutcome;
  action_id: string | null;
  issue_key: string | null;
  status: TicketStatus | null;
  created_id: string | null;
  policy: PolicyResult | null;
  error: string | null;
  can_retry: boolean;
}

export interface KnowledgeSyncReport {
  collection: string;
  embedding_model: string;
  added: Array<string>;
  updated: Array<string>;
  removed: Array<string>;
  unchanged: number;
  rejected: Array<RejectedSource>;
  unavailable: Array<string>;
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
  unknown_availability: Array<string>;
  meet_link: string | null;
  created_at: string;
}

export type MeetingStatus = "awaiting_selection" | "no_common_slot" | "booked" | "cancelled";

export interface MemberSummary {
  member_id: string;
  display_name: string;
  role: Role;
}

export interface MetricFact {
  fact_id: string;
  group: MetricGroup;
  text: string;
}

export type MetricGroup = "velocity" | "commitment" | "defects" | "workload";

export interface ModelCallRecord {
  call_id: string;
  run_id: string;
  team_id: string;
  standup_id: string;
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

export interface OpenRetroRequest {
  minutes: number;
}

export interface OperationsReport {
  since: string;
  model_calls: number;
  cost_usd: number;
  cache_hit_rate: number | null;
  tasks: Array<TaskUsage>;
  standups: Array<Spend>;
  sprints: Array<Spend>;
  traces: Array<TraceSummary>;
}

export interface OperatorAlert {
  alert_id: string;
  team_id: string | null;
  job: ScheduledJob;
  run_id: string;
  text: string;
  raised_at: string;
  cleared_at: string | null;
  cleared_by: string | null;
}

export interface OverrideRequest {
  request_id: string;
  target_status: TicketStatus;
  reason: string;
  corrects_action_id: string | null;
}

export interface PolicyClause {
  clause_id: string;
  clause_text: string;
}

export type PolicyDecision = "allowed" | "denied";

export interface PolicyExplanation {
  issue_key: string;
  current_status: TicketStatus;
  target_status: TicketStatus;
  gate: TransitionGate | null;
  missing_evidence: Array<EvidenceItem>;
}

export interface PolicyResult {
  decision: PolicyDecision;
  policy_version: string;
  clause_id: string;
  clause_text: string;
  missing_evidence: Array<EvidenceItem>;
  reason: string;
}

export interface PostMessageRequest {
  message_id: string;
  text: string;
}

export interface PromoteRequest {
  answer: string;
  passages: Array<string>;
}

export interface Prompt {
  prompt_id: string;
  kind: PromptKind;
  for_member: string;
  options: Array<PromptOption>;
  issue_key: string | null;
  answer: string | null;
}

export type PromptKind = "clarification" | "confirm_resolved" | "slot_selection" | "pdm_approval" | "suggestion";

export interface PromptOption {
  value: string;
  label: string;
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

export interface QualityReport {
  since: string;
  evaluation: EvalRun | null;
  knowledge_gate: Record<string, JsonValue> | null;
  rated_up: number;
  rated_down: number;
  sampled: number;
  faithfulness: number | null;
  faithfulness_gate: number;
  guardrails: Array<GuardrailCount>;
  flagged: Array<FlaggedAnswer>;
}

export type Rating = "up" | "down";

export interface RatingRequest {
  rating: Rating;
  comment: string;
}

export interface RejectedSource {
  name: string;
  reason: string;
}

export interface ReportRisk {
  text: string;
  fact_ids: Array<string>;
}

export interface ReportSection {
  group: MetricGroup;
  text: string;
  fact_ids: Array<string>;
  written_by: WrittenBy;
}

export interface RetroActionItem {
  action_id: string;
  theme: string;
  summary: string;
  status: ActionStatus;
  owner_id: string | null;
  target_date: string | null;
  issue_key: string | null;
  audit_ids: Array<string>;
  problem: string;
}

export type RetroStatus = "collecting" | "analysing" | "reviewing" | "done";

export interface RetroTheme {
  title: string;
  summary: string;
  category: FeedbackCategory;
  comment_count: number;
}

export interface RetroToken {
  token: string;
}

export interface Retrospective {
  retro_id: string;
  team_id: string;
  sprint_id: string;
  sprint_name: string;
  status: RetroStatus;
  opened_at: string;
  closes_at: string;
  closed_at: string | null;
  participants: number;
  comment_count: number;
  unthemed_count: number;
  themes: Array<RetroTheme>;
  template_themes: boolean;
  action_items: Array<RetroActionItem>;
}

export type RiskKind = "blocking_defect" | "open_blocker" | "scope_added" | "spillover" | "not_started" | "reopened" | "unestimated";

export interface RiskSignal {
  kind: RiskKind;
  text: string;
  fact_ids: Array<string>;
}

export type Role = "dev" | "qa" | "pdm" | "scrum_master";

export type RunStatus = "started" | "succeeded" | "skipped" | "failed";

export interface SampledAnswer {
  question_id: string;
  team_id: string;
  answer: string;
  sources: string;
}

export interface ScheduleEntry {
  job: ScheduledJob;
  team_id: string | null;
  description: string;
  enabled: boolean;
  next_run_at: string | null;
  note: string;
  last_run: ScheduledRun | null;
}

export type ScheduledJob = "standup_open" | "retro_open" | "report_generate" | "kb_nightly_sync";

export interface ScheduledRun {
  run_id: string;
  job: ScheduledJob;
  team_id: string | null;
  run_date: string;
  scheduled: boolean;
  requested_by: string;
  status: RunStatus;
  started_at: string;
  finished_at: string | null;
  detail: string;
}

export interface ScopeChange {
  issue_key: string;
  changed_at: string;
  story_points: number | null;
}

export interface ScreenshotCaption {
  summary: string;
  detected_pass_count: number | null;
  detected_fail_count: number | null;
  confidence: number;
}

export type SenderKind = "member" | "assistant" | "system";

export interface SignInRequest {
  member_id: string;
}

export interface SignedIn {
  token: string;
  member: TeamMember;
}

export interface SpanRecord {
  trace_id: string;
  span_id: string;
  parent_id: string | null;
  name: string;
  run_id: string;
  team_id: string;
  started_at: string;
  duration_ms: number;
  error: boolean;
  attributes: Record<string, string | number | number | boolean>;
}

export interface Spend {
  key: string;
  label: string;
  started_on: string | null;
  calls: number;
  cost_usd: number;
}

export interface Sprint {
  sprint_id: string;
  team_id: string;
  name: string;
  state: SprintState;
  start_date: string;
  end_date: string;
  goal: string;
}

export interface SprintMetrics {
  team_id: string;
  sprint: Sprint;
  as_of: string;
  day: number | null;
  length_days: number;
  velocity: VelocityMetrics;
  commitment: CommitmentMetrics;
  defects: DefectMetrics;
  workload: Array<WorkloadShare>;
  facts: Array<MetricFact>;
}

export interface SprintReport {
  report_id: string;
  team_id: string;
  requested_by: string;
  metrics: SprintMetrics;
  summary: string;
  summary_by: WrittenBy;
  sections: Array<ReportSection>;
  risks: Array<ReportRisk>;
  drafts: number;
  generated_at: string;
}

export interface SprintReportRequest {
  sprint_id: string | null;
}

export interface SprintScope {
  sprint_id: string;
  committed: Array<Ticket>;
  added: Array<ScopeChange>;
  removed: Array<ScopeChange>;
}

export type SprintState = "future" | "active" | "closed";

export interface SprintVelocity {
  sprint_id: string;
  name: string;
  completed_points: number | null;
  unestimated: Array<string>;
}

export interface Standup {
  standup_id: string;
  team_id: string;
  opened_at: string;
  closes_at: string;
  closed_at: string | null;
  sprint_name: string;
  tickets: Array<Ticket>;
  attendees: Array<Attendee>;
  summary: string;
}

export interface StreamEvent {
  activity: ActivityEvent | null;
  message: ChannelMessage | null;
  refresh: boolean;
}

export interface TaskUsage {
  task: string;
  calls: number;
  errors: number;
  fallbacks: number;
  cache_hits: number;
  p50_ms: number;
  p95_ms: number;
  cost_usd: number;
}

export interface TeamConfig {
  team_id: string;
  name: string;
  timezone: string;
  standup_time: string;
  standup_window_minutes: number;
  working_days: Array<Weekday>;
  workday_start: string;
  workday_end: string;
  report_history_sprints: number;
  open_standups: boolean;
  open_retros: boolean;
  retro_time: string;
  retro_window_minutes: number;
  write_reports: boolean;
  report_time: string;
  google_groups: Record<string, string>;
}

export interface TeamMember {
  member_id: string;
  team_id: string;
  display_name: string;
  email: string | null;
  role: Role;
  jira_account_id: string | null;
}

export interface TeamSettings {
  timezone: string;
  standup_time: string;
  standup_window_minutes: number;
  working_days: Array<Weekday>;
  open_standups: boolean;
  open_retros: boolean;
  retro_time: string;
  retro_window_minutes: number;
  write_reports: boolean;
  report_time: string;
}

export interface Ticket {
  issue_key: string;
  sprint_id: string | null;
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
  blocked_by: Array<string>;
  created_at: string | null;
  due_date: string | null;
}

export interface TicketAttachment {
  attachment_id: string;
  issue_key: string;
  filename: string;
  media_type: string;
  size_bytes: number;
}

export interface TicketChange {
  issue_key: string;
  changed_at: string;
  changed_by: string | null;
  field: ChangeField;
  before: string | null;
  after: string | null;
}

export interface TicketComment {
  comment_id: string;
  issue_key: string;
  author_id: string | null;
  author_name: string | null;
  text: string;
  created_at: string;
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

export interface TicketOutcome {
  update: TicketUpdate;
  results: Array<JiraWriteResult>;
  problem: string;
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
  blocker_resolution: string | null;
  notes: string;
  submitted_at: string;
}

export interface TimeSlot {
  start: string;
  end: string;
}

export interface TraceSummary {
  run_id: string;
  name: string;
  started_at: string;
  duration_ms: number;
  spans: number;
  model_calls: number;
  errors: number;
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
  rules: Record<string, PolicyClause>;
  evidence_fields: Record<string, Array<string>>;
  gates: Array<TransitionGate>;
}

export interface Upload {
  file_ref: string;
  uploaded_by: string;
  filename: string;
  media_type: string;
  size_bytes: number;
  created_at: string;
}

export interface VelocityMetrics {
  history: Array<SprintVelocity>;
  average_points: number | null;
  in_progress: SprintVelocity | null;
}

export interface WebhookReceipt {
  accepted: boolean;
  duplicate: boolean;
  issue_key: string | null;
}

export type Weekday = "mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun";

export interface WorkloadShare {
  member_id: string | null;
  display_name: string;
  assigned_points: number | null;
  issue_keys: Array<string>;
  unestimated: Array<string>;
}

export type WrittenBy = "model" | "template";
