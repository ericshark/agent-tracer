import type {
  AlertComparator,
  AlertEvent,
  AlertMetric,
  AlertRule,
  ApiKey,
  ApiKeyCreated,
  ApiKeyScope,
  AuditLogList,
  AuthProviders,
  CompareResult,
  Credential,
  Dataset,
  DatasetItem,
  DatasetItemList,
  DatasetTemplate,
  EvalResult,
  Evaluator,
  EvaluatorTemplate,
  Experiment,
  ExperimentComparison,
  ExperimentItemList,
  ModelPrice,
  OnlineEvalRule,
  Organization,
  OrgInvite,
  OrgInviteCreated,
  OrgMember,
  OrgRole,
  PlaygroundModelTarget,
  PlaygroundRunResponse,
  Project,
  ProjectActivity,
  ProjectStats,
  PublicTrace,
  Replay,
  SavedView,
  Score,
  ScoreConfig,
  ScoreDataType,
  ScoreSummary,
  SessionDetail,
  SessionList,
  ShareLink,
  SpanSearchResponse,
  TraceDetail,
  TraceList,
  User,
  UserAnalyticsList,
} from "./types";

interface TraceCapture {
  trace_pk: string;
  span_pk?: string | null;
  capture_id: string;
  input: unknown;
  expected_output: unknown;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(
  path: string,
  options: RequestInit & { text?: boolean } = {},
): Promise<T> {
  const headers: Record<string, string> = {
    ...(options.headers as Record<string, string>),
  };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";

  const response = await fetch(path, { ...options, headers, credentials: options.credentials ?? "same-origin" });
  if (response.status === 204) return undefined as T;

  let body: unknown = null;
  try {
    body = options.text && response.ok ? await response.text() : await response.json();
  } catch {
    /* non-JSON error body */
  }
  if (!response.ok) {
    const detail = (body as { detail?: unknown })?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? (detail[0] as { msg?: string })?.msg ?? "Request failed"
          : `Request failed (${response.status})`;
    if (response.status === 401 && !path.startsWith("/api/auth/")) {
      window.dispatchEvent(new Event("at-unauthorized"));
    }
    throw new ApiError(response.status, message);
  }
  return body as T;
}

export const api = {
  // auth
  authProviders: () => request<AuthProviders>("/api/auth/providers"),
  register: (payload: { email: string; name: string; password: string }) =>
    request<User>("/api/auth/register", { method: "POST", body: JSON.stringify(payload) }),
  login: (payload: { email: string; password: string }) =>
    request<User>("/api/auth/login", { method: "POST", body: JSON.stringify(payload) }),
  me: () => request<User>("/api/auth/me"),
  logout: () => request<void>("/api/auth/logout", { method: "POST" }),
  deleteAccount: (payload: { password?: string; confirm_email?: string }) =>
    request<void>("/api/auth/me", { method: "DELETE", body: JSON.stringify(payload) }),

  // projects
  projectActivity: () => request<Record<string, ProjectActivity>>("/api/projects/activity"),
  listProjects: () => request<Project[]>("/api/projects"),
  createProject: (payload: { name: string; description?: string; organization_id?: string }) =>
    request<Project>("/api/projects", { method: "POST", body: JSON.stringify(payload) }),
  updateProject: (id: string, payload: { name?: string; description?: string }) =>
    request<Project>(`/api/projects/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteProject: (id: string) => request<void>(`/api/projects/${id}`, { method: "DELETE" }),

  // api keys
  listApiKeys: (projectId: string) => request<ApiKey[]>(`/api/projects/${projectId}/api-keys`),
  createApiKey: (projectId: string, name: string, scopes?: ApiKeyScope[]) =>
    request<ApiKeyCreated>(`/api/projects/${projectId}/api-keys`, {
      method: "POST",
      body: JSON.stringify(scopes && scopes.length > 0 ? { name, scopes } : { name }),
    }),
  revokeApiKey: (projectId: string, keyId: string) =>
    request<ApiKey>(`/api/projects/${projectId}/api-keys/${keyId}`, { method: "DELETE" }),

  // replay credentials
  listCredentials: (projectId: string) =>
    request<Credential[]>(`/api/projects/${projectId}/credentials`),
  putCredential: (
    projectId: string,
    payload: { provider: string; api_key: string; base_url?: string | null },
  ) =>
    request<Credential>(`/api/projects/${projectId}/credentials`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteCredential: (projectId: string, provider: string) =>
    request<void>(`/api/projects/${projectId}/credentials/${provider}`, { method: "DELETE" }),

  // model prices
  listModelPrices: (projectId: string) =>
    request<ModelPrice[]>(`/api/projects/${projectId}/model-prices`),
  putModelPrice: (
    projectId: string,
    payload: {
      model_prefix: string;
      input_per_mtok: number;
      output_per_mtok: number;
      cache_read_per_mtok?: number | null;
      cache_write_per_mtok?: number | null;
    },
  ) =>
    request<ModelPrice>(`/api/projects/${projectId}/model-prices`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteModelPrice: (projectId: string, priceId: string) =>
    request<void>(`/api/projects/${projectId}/model-prices/${priceId}`, { method: "DELETE" }),

  // traces
  listTraces: (
    projectId: string,
    params: {
      status?: string;
      q?: string;
      session_id?: string;
      user_id?: string;
      environment?: string;
      prompt_revision?: string;
      score_name?: string;
      score_min?: number;
      score_max?: number;
      before?: string;
      limit?: number;
      offset?: number;
    },
  ) => {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== "") search.set(key, String(value));
    }
    return request<TraceList>(`/api/projects/${projectId}/traces?${search}`);
  },
  getTrace: (tracePk: string) => request<TraceDetail>(`/api/traces/${tracePk}`),
  deleteTrace: (tracePk: string) => request<void>(`/api/traces/${tracePk}`, { method: "DELETE" }),
  projectStats: (projectId: string, hours = 24) =>
    request<ProjectStats>(`/api/projects/${projectId}/stats?hours=${hours}`),

  // datasets
  listDatasetTemplates: () => request<DatasetTemplate[]>("/api/dataset-templates"),
  createDatasetFromTemplate: (
    projectId: string,
    payload: { template_key: string; name?: string; description?: string },
  ) =>
    request<Dataset>(`/api/projects/${projectId}/datasets/from-template`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listDatasets: (projectId: string) => request<Dataset[]>(`/api/projects/${projectId}/datasets`),
  createDataset: (projectId: string, payload: { name: string; description?: string; capture?: TraceCapture }) =>
    request<Dataset>(`/api/projects/${projectId}/datasets`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getDataset: (datasetId: string) => request<Dataset>(`/api/datasets/${datasetId}`),
  updateDataset: (datasetId: string, payload: { name?: string; description?: string }) =>
    request<Dataset>(`/api/datasets/${datasetId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteDataset: (datasetId: string) =>
    request<void>(`/api/datasets/${datasetId}`, { method: "DELETE" }),
  listDatasetItems: (datasetId: string, params: { limit?: number; offset?: number } = {}) =>
    request<DatasetItemList>(
      `/api/datasets/${datasetId}/items?limit=${params.limit ?? 50}&offset=${params.offset ?? 0}`,
    ),
  createDatasetItems: (
    datasetId: string,
    items: Array<{ input: unknown; expected_output?: unknown; metadata?: unknown }>,
  ) =>
    request<DatasetItem[]>(`/api/datasets/${datasetId}/items`, {
      method: "POST",
      body: JSON.stringify({ items }),
    }),
  addTracesToDataset: (
    datasetId: string,
    sources: TraceCapture[],
  ) =>
    request<DatasetItem[]>(`/api/datasets/${datasetId}/items/from-traces`, {
      method: "POST",
      body: JSON.stringify({ sources }),
    }),
  updateDatasetItem: (
    itemId: string,
    payload: { input?: unknown; expected_output?: unknown; archived?: boolean },
  ) =>
    request<DatasetItem>(`/api/dataset-items/${itemId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteDatasetItem: (itemId: string) =>
    request<void>(`/api/dataset-items/${itemId}`, { method: "DELETE" }),
  importDataset: (datasetId: string, format: "jsonl" | "csv", content: string) =>
    request<DatasetItem[]>(`/api/datasets/${datasetId}/import`, {
      method: "POST",
      body: JSON.stringify({ format, content }),
    }),
  exportDataset: (datasetId: string) =>
    request<string>(`/api/datasets/${datasetId}/export`, { text: true }),

  // evaluators
  listTemplates: () => request<EvaluatorTemplate[]>("/api/evaluator-templates"),
  listEvaluators: (projectId: string) =>
    request<Evaluator[]>(`/api/projects/${projectId}/evaluators`),
  createEvaluator: (
    projectId: string,
    payload: { name: string; template: string; config: Record<string, unknown> },
  ) =>
    request<Evaluator>(`/api/projects/${projectId}/evaluators`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateEvaluator: (
    evaluatorId: string,
    payload: { name?: string; config?: Record<string, unknown> },
  ) =>
    request<Evaluator>(`/api/evaluators/${evaluatorId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  dryRunEvaluator: (
    projectId: string,
    payload: {
      template: string;
      config: Record<string, unknown>;
      trace_pk: string;
      span_pk?: string | null;
      expected?: unknown;
    },
  ) =>
    request<EvalResult>(`/api/projects/${projectId}/evaluators/dry-run`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteEvaluator: (evaluatorId: string) =>
    request<void>(`/api/evaluators/${evaluatorId}`, { method: "DELETE" }),
  evaluateTrace: (tracePk: string, evaluatorIds: string[], spanPk?: string | null) =>
    request<EvalResult[]>(`/api/traces/${tracePk}/evaluate`, {
      method: "POST",
      body: JSON.stringify({ evaluator_ids: evaluatorIds, span_pk: spanPk ?? null }),
    }),

  // experiments
  listExperiments: (projectId: string) =>
    request<Experiment[]>(`/api/projects/${projectId}/experiments`),
  createExperiment: (
    projectId: string,
    payload: {
      name: string;
      dataset_id: string;
      target: { model: string; system?: string; messages?: unknown[] };
      evaluator_ids: string[];
      metadata?: Record<string, unknown>;
    },
  ) =>
    request<Experiment>(`/api/projects/${projectId}/experiments`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  approveBaseline: (id: string) =>
    request<Experiment>(`/api/experiments/${id}/baseline`, { method: "PUT" }),
  getExperiment: (experimentId: string) =>
    request<Experiment>(`/api/experiments/${experimentId}`),
  listExperimentItems: (
    experimentId: string,
    params: { limit?: number; offset?: number } = {},
  ) =>
    request<ExperimentItemList>(
      `/api/experiments/${experimentId}/items?limit=${params.limit ?? 100}&offset=${params.offset ?? 0}`,
    ),
  deleteExperiment: (experimentId: string) =>
    request<void>(`/api/experiments/${experimentId}`, { method: "DELETE" }),
  compareExperiments: (ids: string[]) =>
    request<ExperimentComparison>(`/api/experiments/compare?ids=${ids.join(",")}`),

  // scores
  listScores: (tracePk: string) => request<Score[]>(`/api/traces/${tracePk}/scores`),
  createScore: (
    tracePk: string,
    payload: {
      name: string;
      value: number | boolean | string;
      span_pk?: string | null;
      comment?: string;
    },
  ) =>
    request<Score>(`/api/traces/${tracePk}/scores`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteScore: (scoreId: string) => request<void>(`/api/scores/${scoreId}`, { method: "DELETE" }),
  scoreSummary: (projectId: string, hours = 168) =>
    request<ScoreSummary[]>(`/api/projects/${projectId}/scores/summary?hours=${hours}`),

  // score configs
  listScoreConfigs: (projectId: string) =>
    request<ScoreConfig[]>(`/api/projects/${projectId}/score-configs`),
  putScoreConfig: (
    projectId: string,
    payload: {
      name: string;
      data_type: ScoreDataType;
      min_value?: number | null;
      max_value?: number | null;
      categories?: string[] | null;
      description?: string | null;
    },
  ) =>
    request<ScoreConfig>(`/api/projects/${projectId}/score-configs`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteScoreConfig: (projectId: string, configId: string) =>
    request<void>(`/api/projects/${projectId}/score-configs/${configId}`, { method: "DELETE" }),

  // replay
  createReplay: (
    spanPk: string,
    payload: {
      provider?: string;
      model?: string;
      messages?: Array<{ role: string; content: unknown }>;
      system?: string;
      params?: Record<string, unknown>;
    },
  ) =>
    request<Replay>(`/api/spans/${spanPk}/replays`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listReplays: (spanPk: string) => request<Replay[]>(`/api/spans/${spanPk}/replays`),

  // compare
  compare: (base: string, other: string) =>
    request<CompareResult>(`/api/compare?base=${base}&other=${other}`),

  // share
  createShare: (tracePk: string, expiresInHours?: number) =>
    request<ShareLink>(`/api/traces/${tracePk}/shares`, {
      method: "POST",
      body: JSON.stringify(expiresInHours ? { expires_in_hours: expiresInHours } : {}),
    }),
  sharePreview: (tracePk: string) => request<PublicTrace>(`/api/traces/${tracePk}/share-preview`),
  listShares: (tracePk: string) => request<ShareLink[]>(`/api/traces/${tracePk}/shares`),
  revokeShare: (shareId: string) =>
    request<ShareLink>(`/api/shares/${shareId}`, { method: "DELETE" }),
  getSharedTrace: (token: string) => request<PublicTrace>("/api/share", {
    method: "POST", credentials: "omit", body: JSON.stringify({ token }),
  }),

  // sessions & user analytics
  listSessions: (
    projectId: string,
    params: { q?: string; user_id?: string; limit?: number; offset?: number } = {},
  ) => {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== "") search.set(key, String(value));
    }
    return request<SessionList>(`/api/projects/${projectId}/sessions?${search}`);
  },
  getSession: (projectId: string, sessionId: string) =>
    request<SessionDetail>(
      `/api/projects/${projectId}/sessions/${encodeURIComponent(sessionId)}`,
    ),
  listUsersAnalytics: (
    projectId: string,
    params: { q?: string; limit?: number; offset?: number } = {},
  ) => {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== "") search.set(key, String(value));
    }
    return request<UserAnalyticsList>(`/api/projects/${projectId}/users?${search}`);
  },

  // playground
  runPlayground: (
    projectId: string,
    payload: {
      targets: PlaygroundModelTarget[];
      system?: string;
      messages: Array<{ role: string; content: unknown }>;
      variables?: Record<string, string>;
      max_tokens?: number;
    },
  ) =>
    request<PlaygroundRunResponse>(`/api/projects/${projectId}/playground/run`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // online eval rules
  listOnlineEvalRules: (projectId: string) =>
    request<OnlineEvalRule[]>(`/api/projects/${projectId}/online-eval-rules`),
  createOnlineEvalRule: (
    projectId: string,
    payload: {
      evaluator_id: string;
      enabled?: boolean;
      sample_rate?: number;
      filter_name?: string | null;
      filter_environment?: string | null;
      filter_status?: "ok" | "error" | null;
    },
  ) =>
    request<OnlineEvalRule>(`/api/projects/${projectId}/online-eval-rules`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateOnlineEvalRule: (
    ruleId: string,
    payload: {
      enabled?: boolean;
      sample_rate?: number;
      filter_name?: string | null;
      filter_environment?: string | null;
      filter_status?: "ok" | "error" | null;
    },
  ) =>
    request<OnlineEvalRule>(`/api/online-eval-rules/${ruleId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteOnlineEvalRule: (ruleId: string) =>
    request<void>(`/api/online-eval-rules/${ruleId}`, { method: "DELETE" }),

  // alerts
  listAlerts: (projectId: string) => request<AlertRule[]>(`/api/projects/${projectId}/alerts`),
  createAlert: (
    projectId: string,
    payload: {
      name: string;
      enabled?: boolean;
      metric: AlertMetric;
      score_name?: string | null;
      comparator: AlertComparator;
      threshold: number;
      window_minutes?: number;
      cooldown_minutes?: number;
      webhook_url: string;
      webhook_secret?: string | null;
    },
  ) =>
    request<AlertRule>(`/api/projects/${projectId}/alerts`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateAlert: (
    ruleId: string,
    payload: {
      name?: string;
      enabled?: boolean;
      threshold?: number;
      window_minutes?: number;
      cooldown_minutes?: number;
      webhook_url?: string;
      webhook_secret?: string | null;
    },
  ) =>
    request<AlertRule>(`/api/alerts/${ruleId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteAlert: (ruleId: string) => request<void>(`/api/alerts/${ruleId}`, { method: "DELETE" }),
  testAlert: (ruleId: string) =>
    request<AlertEvent>(`/api/alerts/${ruleId}/test`, { method: "POST" }),
  listAlertEvents: (projectId: string, limit = 50) =>
    request<AlertEvent[]>(`/api/projects/${projectId}/alert-events?limit=${limit}`),

  // full-text span search & saved views
  searchSpans: (
    projectId: string,
    params: { q: string; kind?: string; status?: string; limit?: number },
  ) => {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== "") search.set(key, String(value));
    }
    return request<SpanSearchResponse>(`/api/projects/${projectId}/search?${search}`);
  },
  listSavedViews: (projectId: string) =>
    request<SavedView[]>(`/api/projects/${projectId}/views`),
  createSavedView: (projectId: string, payload: { name: string; filters: Record<string, string> }) =>
    request<SavedView>(`/api/projects/${projectId}/views`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteSavedView: (projectId: string, viewId: string) =>
    request<void>(`/api/projects/${projectId}/views/${viewId}`, { method: "DELETE" }),

  // organizations, team RBAC, invites & audit log
  listOrgs: () => request<Organization[]>("/api/orgs"),
  createOrg: (payload: { name: string; slug?: string }) =>
    request<Organization>("/api/orgs", { method: "POST", body: JSON.stringify(payload) }),
  listOrgMembers: (orgId: string) => request<OrgMember[]>(`/api/orgs/${orgId}/members`),
  updateOrgMemberRole: (orgId: string, userId: string, role: OrgRole) =>
    request<OrgMember>(`/api/orgs/${orgId}/members/${userId}`, {
      method: "PATCH",
      body: JSON.stringify({ role }),
    }),
  removeOrgMember: (orgId: string, userId: string) =>
    request<void>(`/api/orgs/${orgId}/members/${userId}`, { method: "DELETE" }),
  listOrgInvites: (orgId: string) => request<OrgInvite[]>(`/api/orgs/${orgId}/invites`),
  createOrgInvite: (orgId: string, payload: { email: string; role: OrgRole }) =>
    request<OrgInviteCreated>(`/api/orgs/${orgId}/invites`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  revokeOrgInvite: (orgId: string, inviteId: string) =>
    request<void>(`/api/orgs/${orgId}/invites/${inviteId}`, { method: "DELETE" }),
  acceptOrgInvite: (token: string) =>
    request<Organization>("/api/invites/accept", {
      method: "POST",
      body: JSON.stringify({ token }),
    }),
  listAuditLogs: (
    orgId: string,
    params: { action?: string; resource_type?: string; project_id?: string; limit?: number; offset?: number } = {},
  ) => {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== "") search.set(key, String(value));
    }
    return request<AuditLogList>(`/api/orgs/${orgId}/audit-logs?${search}`);
  },
};
