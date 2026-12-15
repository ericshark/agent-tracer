export type OrgRole = "owner" | "admin" | "member" | "viewer";

export interface User {
  id: string;
  email: string;
  name: string;
  created_at: string;
  has_password: boolean;
  google_connected: boolean;
}

export interface AuthProviders {
  google: boolean;
}

export interface ProjectActivity {
  trace_count: number;
  error_count: number;
  last_trace_at: string | null;
}

export interface Project {
  id: string;
  organization_id: string;
  name: string;
  description: string | null;
  created_at: string;
  my_role?: OrgRole | null;
}

export type ApiKeyScope = "ingest" | "read" | "write";

export interface ApiKey {
  id: string;
  name: string;
  key_prefix: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  scopes?: ApiKeyScope[] | string[] | null;
}

export interface ApiKeyCreated extends ApiKey {
  key: string;
}

export interface Credential {
  provider: "anthropic" | "openai" | "gemini";
  masked_key: string;
  base_url: string | null;
  updated_at: string;
}

export interface ModelPrice {
  id: string;
  model_prefix: string;
  input_per_mtok: number;
  output_per_mtok: number;
  cache_read_per_mtok: number | null;
  cache_write_per_mtok: number | null;
}

export type TraceStatus = "running" | "ok" | "error";

export type SpanKind =
  | "AGENT"
  | "LLM"
  | "TOOL"
  | "CHAIN"
  | "RETRIEVER"
  | "EMBEDDING"
  | "GUARDRAIL"
  | "UNKNOWN";

export interface TraceGitInfo {
  branch?: string | null;
  base_branch?: string | null;
  commit_sha?: string | null;
  diff_url?: string | null;
  patch?: string | null;
  files_changed?: number | null;
  additions?: number | null;
  deletions?: number | null;
}

export interface TraceTestResults {
  status: "passed" | "failed" | "error";
  passed: number;
  failed: number;
  skipped: number;
  duration_ms?: number | null;
  coverage_pct?: number | null;
  failed_tests?: string[];
  command?: string | null;
}

export interface TraceSummary {
  id: string;
  trace_id: string;
  name: string;
  status: TraceStatus;
  session_id: string | null;
  started_at: string;
  ended_at: string | null;
  duration_ms: number | null;
  span_count: number;
  error_count: number;
  llm_call_count: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  meta: Record<string, unknown> | null;
  user_id?: string | null;
  tags?: string[] | null;
  environment?: string | null;
  release?: string | null;
  git?: TraceGitInfo | null;
  test_results?: TraceTestResults | null;
  /** score name → mean value, or the latest label for categorical scores */
  scores?: Record<string, number | string> | null;
}

export interface Span {
  id: string;
  span_id: string;
  parent_span_id: string | null;
  name: string;
  kind: SpanKind;
  status: TraceStatus;
  started_at: string;
  ended_at: string | null;
  duration_ms: number | null;
  input: unknown;
  output: unknown;
  attributes: Record<string, unknown> | null;
  events: Array<{ name: string; timestamp: string; attributes?: Record<string, unknown> }> | null;
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens?: number | null;
  cache_creation_tokens?: number | null;
  reasoning_tokens?: number | null;
  ttft_ms?: number | null;
  cost_usd: number | null;
  error_type: string | null;
  error_message: string | null;
  error_stacktrace: string | null;
}

export interface TraceDetail extends TraceSummary {
  spans: Span[];
}

export interface TraceList {
  items: TraceSummary[];
  total: number;
  limit: number;
  offset: number;
  next_cursor?: string | null;
}

export interface StatsBucket {
  bucket_start: string;
  trace_count: number;
  error_count: number;
  avg_duration_ms: number | null;
  total_tokens: number;
  cost_usd: number;
}

export interface ProjectStats {
  window_hours: number;
  trace_count: number;
  error_count: number;
  error_rate: number;
  avg_duration_ms: number | null;
  p95_duration_ms: number | null;
  total_input_tokens: number;
  total_output_tokens: number;
  total_cost_usd: number;
  buckets: StatsBucket[];
}

export interface Replay {
  id: string;
  span_pk: string;
  provider: string;
  model: string;
  input: {
    messages: Array<{ role: string; content: unknown }>;
    system: string | null;
    model: string;
    params: Record<string, unknown>;
  };
  output: { role?: string; content?: string; simulated?: boolean; stop_reason?: string } | null;
  status: "ok" | "error";
  error_message: string | null;
  latency_ms: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_usd: number | null;
  created_at: string;
}

export interface ShareLink {
  id: string;
  token: string;
  created_at: string;
  expires_at: string | null;
  revoked_at: string | null;
}

export interface PublicTrace {
  duration_ms: number | null;
  span_count: number;
  error_count: number;
  llm_call_count: number;
  input_tokens: number;
  output_tokens: number;
}

export interface SpanBrief {
  id: string;
  span_id: string;
  name: string;
  kind: SpanKind;
  status: TraceStatus;
  duration_ms: number | null;
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_usd: number | null;
  error_message: string | null;
}

export interface DiffDelta {
  status_changed: boolean;
  input_changed: boolean;
  output_changed: boolean;
  duration_ms?: number;
  input_tokens?: number;
  output_tokens?: number;
  cost_usd?: number;
}

export interface DiffNode {
  change: "matched" | "added" | "removed";
  base: SpanBrief | null;
  other: SpanBrief | null;
  delta: DiffDelta | null;
  children: DiffNode[];
}

export interface CompareResult {
  base: TraceSummary;
  other: TraceSummary;
  nodes: DiffNode[];
  summary: { matched: number; added: number; removed: number; changed: number };
}

export interface Dataset {
  id: string;
  name: string;
  description: string | null;
  created_at: string;
  item_count: number;
}

export interface DatasetTemplate {
  key: string;
  name: string;
  category: string;
  description: string;
  item_count: number;
  recommended_evaluators: string[];
  sample_questions: string[];
}

export interface DatasetItem {
  id: string;
  dataset_id: string;
  input: unknown;
  expected_output: unknown;
  meta: Record<string, unknown> | null;
  source_trace_pk: string | null;
  source_span_pk: string | null;
  archived_at: string | null;
  created_at: string;
}

export interface DatasetItemList {
  items: DatasetItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface TemplateParam {
  name: string;
  type: "string" | "number" | "boolean" | "string_list" | "json" | "select";
  description: string;
  default: unknown;
  required: boolean;
  options: string[];
}

export interface EvaluatorTemplate {
  key: string;
  kind: "code" | "trajectory" | "llm_judge";
  title: string;
  description: string;
  data_type: string;
  needs_expected: boolean;
  needs_trace: boolean;
  params: TemplateParam[];
}

export interface Evaluator {
  id: string;
  name: string;
  template: string;
  config: Record<string, unknown>;
  created_at: string;
}

export interface ClaimVerdict {
  claim: string;
  verdict: "supported" | "unsupported" | "contradicted";
  evidence?: string;
}

export interface EvalResult {
  name: string | null;
  value: number | boolean | string | null;
  data_type: string;
  comment: string | null;
  error: string | null;
  metadata?: Record<string, unknown> | null;
}

export interface ItemScore {
  value: number | boolean | string | null;
  data_type: string | null;
  comment: string | null;
  source?: string;
  error?: string;
  metadata?: Record<string, unknown> | null;
}

export interface ExperimentSummary {
  item_count: number;
  error_count: number;
  avg_latency_ms: number | null;
  p95_latency_ms: number | null;
  total_cost_usd: number;
  total_tokens: number;
  scores: Record<
    string,
    { data_type: string | null; count: number; mean: number | null; errors: number }
  >;
}

export interface Experiment {
  id: string;
  name: string;
  description: string | null;
  status: "pending" | "running" | "completed" | "failed";
  dataset_id: string | null;
  target: { type?: string; model?: string; system?: string; messages?: unknown[] };
  evaluator_ids: string[];
  evaluator_snapshot: Array<{ id: string; name: string; template: string; config: unknown }> | null;
  prompt_revision: string | null;
  case_revision: string | null;
  approved_baseline_id: string | null;
  summary: ExperimentSummary | null;
  meta: Record<string, unknown> | null;
  error: string | null;
  created_at: string;
  completed_at: string | null;
  item_count: number;
  completed_count: number;
}

export interface ExperimentItem {
  case_id: string | null;
  case_metadata: unknown;
  id: string;
  dataset_item_id: string | null;
  input: unknown;
  expected_output: unknown;
  output: unknown;
  status: "pending" | "ok" | "error";
  error: string | null;
  trace_pk: string | null;
  latency_ms: number | null;
  cost_usd: number | null;
  scores: Record<string, ItemScore> | null;
}

export interface ExperimentItemList {
  items: ExperimentItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface CompareScoreEntry {
  experiment_id: string;
  mean: number | null;
  count: number;
  paired?: number;
  delta?: number | null;
  improved?: number;
  regressed?: number;
  unchanged?: number;
  ci_low?: number | null;
  ci_high?: number | null;
}

export interface ExperimentComparison {
  experiments: Experiment[];
  baseline_id: string;
  coverage: Record<string, Record<string, number>>;
  scores: Record<string, CompareScoreEntry[]>;
  rows: Array<{
    key: string;
    input: unknown;
    expected_output: unknown;
    changes: Record<string, string>;
    cells: Record<
      string,
      {
        input: unknown;
        expected_output: unknown;
        output: unknown;
        status: string;
        error: string | null;
        scores: Record<string, ItemScore>;
        latency_ms: number | null;
        trace_pk: string | null;
      }
    >;
  }>;
}

export type ScoreDataType = "numeric" | "boolean" | "categorical";

export interface Score {
  id: string;
  trace_pk: string;
  span_pk: string | null;
  name: string;
  data_type: ScoreDataType;
  value: number | null;
  string_value: string | null;
  comment: string | null;
  source: "sdk" | "api" | "human" | "evaluator";
  author_id: string | null;
  meta?: Record<string, unknown> | null;
  created_at: string;
}

export interface ScoreSummary {
  name: string;
  data_type: ScoreDataType;
  count: number;
  mean: number | null;
  min: number | null;
  max: number | null;
  distribution: Record<string, number>;
  series: Array<{ bucket_start: string; count: number; mean: number | null }>;
}

export interface ScoreConfig {
  id: string;
  name: string;
  data_type: ScoreDataType;
  min_value: number | null;
  max_value: number | null;
  categories: string[] | null;
  description: string | null;
}

export type LiveEvent =
  | { type: "connected" }
  | { type: "score.created"; trace_pk: string; score: Score }
  | { type: "experiment.updated"; experiment_id: string; status: string }
  | { type: "trace.updated"; trace: TraceSummary }
  | { type: "span.upserted"; trace_pk: string; trace_id: string; span: Span };

export interface SessionSummary {
  session_id: string;
  trace_count: number;
  error_count: number;
  first_started_at: string;
  last_started_at: string;
  total_duration_ms: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_cost_usd: number;
  user_id: string | null;
  latest_trace_name: string;
}

export interface SessionList {
  items: SessionSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface SessionTurn extends TraceSummary {
  root_span_id: string | null;
  root_input: unknown;
  root_output: unknown;
}

export interface SessionDetail {
  session_id: string;
  trace_count: number;
  error_count: number;
  first_started_at: string;
  last_started_at: string;
  total_duration_ms: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_cost_usd: number;
  user_id: string | null;
  traces: SessionTurn[];
}

export interface UserAnalyticsItem {
  user_id: string;
  trace_count: number;
  session_count: number;
  error_count: number;
  error_rate: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  total_cost_usd: number;
  first_seen_at: string;
  last_seen_at: string;
}

export interface UserAnalyticsList {
  items: UserAnalyticsItem[];
  total: number;
  limit: number;
  offset: number;
}

export type ProviderName = "simulation" | "anthropic" | "openai" | "gemini";

export interface PlaygroundModelTarget {
  model: string;
  provider?: ProviderName | null;
  params?: Record<string, unknown>;
}

export interface PlaygroundModelResult {
  model: string;
  provider: string;
  status: "ok" | "error";
  output: {
    role?: string;
    content?: string;
    simulated?: boolean;
    stop_reason?: string;
    tool_calls?: Array<{ id?: string; name: string; input?: unknown }>;
  } | null;
  error_message: string | null;
  latency_ms: number;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens: number | null;
  cost_usd: number | null;
}

export interface PlaygroundRunResponse {
  results: PlaygroundModelResult[];
}

export interface OnlineEvalRule {
  id: string;
  project_id: string;
  evaluator_id: string;
  enabled: boolean;
  sample_rate: number;
  filter_name: string | null;
  filter_environment: string | null;
  filter_status: "ok" | "error" | null;
  created_at: string;
}

export type AlertMetric = "error_rate" | "p95_latency_ms" | "cost_usd" | "score_mean";
export type AlertComparator = "gt" | "lt";

export interface AlertRule {
  id: string;
  project_id: string;
  name: string;
  enabled: boolean;
  metric: AlertMetric;
  score_name: string | null;
  comparator: AlertComparator;
  threshold: number;
  window_minutes: number;
  cooldown_minutes: number;
  webhook_url: string;
  has_secret: boolean;
  last_triggered_at: string | null;
  created_at: string;
}

export interface AlertEvent {
  id: string;
  alert_rule_id: string;
  alert_rule_name: string | null;
  project_id: string;
  triggered_at: string;
  metric_value: number;
  threshold: number;
  status: "sent" | "failed";
  error: string | null;
}

export interface SpanSearchHit {
  span_pk: string;
  span_id: string;
  trace_pk: string;
  trace_id: string;
  trace_name: string;
  name: string;
  kind: SpanKind;
  status: TraceStatus;
  model: string | null;
  started_at: string;
  duration_ms: number | null;
  snippet: string;
}

export interface SpanSearchResponse {
  query: string;
  items: SpanSearchHit[];
  total: number;
}

export interface SavedView {
  id: string;
  project_id: string;
  created_by: string | null;
  name: string;
  filters: Record<string, string>;
  created_at: string;
}

export interface Organization {
  id: string;
  name: string;
  slug: string;
  created_at: string;
  my_role: OrgRole | null;
  member_count: number;
}

export interface OrgMember {
  user_id: string;
  email: string;
  name: string;
  role: OrgRole;
  created_at: string;
}

export interface OrgInvite {
  id: string;
  organization_id: string;
  email: string;
  role: OrgRole;
  invited_by: string | null;
  expires_at: string;
  accepted_at: string | null;
  created_at: string;
}

export interface OrgInviteCreated extends OrgInvite {
  token: string;
}

export interface AuditLogEntry {
  id: string;
  organization_id: string;
  project_id: string | null;
  actor_id: string | null;
  actor_email: string | null;
  actor_name: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  metadata: Record<string, unknown> | null;
  created_at: string;
}

export interface AuditLogList {
  items: AuditLogEntry[];
  total: number;
  limit: number;
  offset: number;
}

export function canEditRole(role?: OrgRole | null): boolean {
  return !role || role === "member" || role === "admin" || role === "owner";
}

export function canAdminRole(role?: OrgRole | null): boolean {
  return !role || role === "admin" || role === "owner";
}
