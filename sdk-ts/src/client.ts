/**
 * Core AgentTracer client, SpanHandle, TraceHandle, DatasetsClient, and experiments.
 */

import { getContext, runWithContext } from "./context.js";
import { BatchExporter, NoopExporter, type ExporterLike } from "./exporter.js";
import { newSpanId, newTraceId } from "./ids.js";
import { instrumentAnthropic as _instrumentAnthropic, instrumentOpenAI as _instrumentOpenAI } from "./instrument.js";
import { defaultRedactor, type RedactorFn } from "./redact.js";
import { MAX_VALUE_BYTES, safeJson } from "./serialize.js";

export type SpanKind =
  | "AGENT"
  | "LLM"
  | "TOOL"
  | "CHAIN"
  | "RETRIEVER"
  | "EMBEDDING"
  | "GUARDRAIL"
  | "UNKNOWN";

export type ScoreValue = number | boolean | string;

export class ApiError extends Error {
  readonly statusCode: number;

  constructor(statusCode: number, message: string) {
    super(`Agent Tracer API error ${statusCode}: ${message}`);
    this.name = "ApiError";
    this.statusCode = statusCode;
  }
}

function readEnv(key: string): string | undefined {
  try {
    const proc = (globalThis as unknown as { process?: { env?: Record<string, string | undefined> } })
      .process;
    return proc?.env?.[key];
  } catch {
    return undefined;
  }
}

function nowMs(): number {
  if (typeof globalThis.performance?.now === "function") {
    return globalThis.performance.now();
  }
  return Date.now();
}

export class ApiClient {
  readonly baseUrl: string;
  private readonly apiKey: string | undefined;
  private readonly timeoutMs: number;
  private readonly fetchImpl: typeof globalThis.fetch;

  constructor(
    baseUrl: string,
    apiKey: string | undefined,
    options?: { timeoutMs?: number; fetch?: typeof globalThis.fetch },
  ) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.apiKey = apiKey;
    this.timeoutMs = options?.timeoutMs ?? 30_000;
    this.fetchImpl = options?.fetch ?? globalThis.fetch.bind(globalThis);
  }

  async request<T = unknown>(
    method: string,
    path: string,
    options?: { params?: Record<string, string | number | undefined>; body?: unknown },
  ): Promise<T> {
    if (!this.apiKey) {
      throw new ApiError(
        401,
        "no API key configured (set AGENT_TRACER_API_KEY or pass apiKey)",
      );
    }
    let url = this.baseUrl + path;
    if (options?.params) {
      const sp = new URLSearchParams();
      for (const [k, v] of Object.entries(options.params)) {
        if (v !== undefined) sp.set(k, String(v));
      }
      const qs = sp.toString();
      if (qs) url += `?${qs}`;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    if (typeof (timer as unknown as { unref?: () => void }).unref === "function") {
      (timer as unknown as { unref: () => void }).unref();
    }
    try {
      const headers: Record<string, string> = {
        Authorization: `Bearer ${this.apiKey}`,
      };
      let bodyStr: string | undefined;
      if (options?.body !== undefined) {
        headers["Content-Type"] = "application/json";
        bodyStr = JSON.stringify(options.body);
      }
      const res = await this.fetchImpl(url, {
        method,
        headers,
        body: bodyStr,
        signal: controller.signal,
      });
      if (res.status >= 400) {
        let detail: string | undefined;
        try {
          const parsed = (await res.json()) as { detail?: unknown };
          if (parsed?.detail !== undefined) detail = String(parsed.detail);
        } catch {
          // fall through to text
        }
        const msg = detail ?? (await res.text().catch(() => "")).slice(0, 500);
        throw new ApiError(res.status, msg);
      }
      if (res.status === 204) {
        return undefined as T;
      }
      const text = await res.text();
      if (!text) return undefined as T;
      return JSON.parse(text) as T;
    } finally {
      clearTimeout(timer);
    }
  }

  get<T = unknown>(path: string, params?: Record<string, string | number | undefined>): Promise<T> {
    return this.request<T>("GET", path, { params });
  }

  post<T = unknown>(path: string, body: unknown): Promise<T> {
    return this.request<T>("POST", path, { body });
  }
}

export interface UsageOptions {
  inputTokens?: number | null;
  outputTokens?: number | null;
  cacheReadTokens?: number | null;
  cacheCreationTokens?: number | null;
  reasoningTokens?: number | null;
  costUsd?: number | null;
}

export interface ScoreOptions {
  traceId?: string;
  spanId?: string;
  comment?: string;
  metadata?: Record<string, unknown>;
  externalId?: string;
}

export interface TraceGitInfo {
  branch?: string;
  baseBranch?: string;
  base_branch?: string;
  commitSha?: string;
  commit_sha?: string;
  diffUrl?: string;
  diff_url?: string;
  patch?: string;
  filesChanged?: number;
  files_changed?: number;
  additions?: number;
  deletions?: number;
}

export interface TraceTestResults {
  status: "passed" | "failed" | "error";
  passed?: number;
  failed?: number;
  skipped?: number;
  durationMs?: number;
  duration_ms?: number;
  coveragePct?: number;
  coverage_pct?: number;
  failedTests?: string[];
  failed_tests?: string[];
  command?: string;
}

export interface TraceOptions {
  sessionId?: string;
  metadata?: Record<string, unknown>;
  traceId?: string;
  userId?: string;
  tags?: string[];
  environment?: string;
  release?: string;
  git?: TraceGitInfo;
  testResults?: TraceTestResults;
}

export interface SpanOptions {
  kind?: SpanKind;
  input?: unknown;
  attributes?: Record<string, unknown>;
  model?: string;
}

export interface LlmSpanOptions extends Omit<SpanOptions, "kind" | "model"> {
  name?: string;
  messages?: unknown[];
  system?: string;
  promptName?: string;
  promptRevision?: string;
}

export interface ObserveOptions {
  name?: string;
  kind?: SpanKind;
  captureArgs?: boolean;
  captureResult?: boolean;
}

export interface SpanEvent {
  name: string;
  timestamp: string;
  attributes: Record<string, unknown>;
}

export interface SpanError {
  type: string;
  message: string;
  stacktrace?: string;
}

export class SpanHandle {
  private readonly tracer: AgentTracer;
  readonly traceId: string;
  readonly spanId: string;
  readonly parentSpanId: string | null;
  readonly name: string;
  readonly kind: SpanKind;
  readonly startedAt: string;
  endedAt: string | null = null;
  status: "running" | "ok" | "error" = "running";
  input: unknown;
  output: unknown = null;
  attributes: Record<string, unknown>;
  events: SpanEvent[] = [];
  model: string | null;
  inputTokens: number | null = null;
  outputTokens: number | null = null;
  cacheReadTokens: number | null = null;
  cacheCreationTokens: number | null = null;
  reasoningTokens: number | null = null;
  ttftMs: number | null = null;
  costUsd: number | null = null;
  error: SpanError | null = null;
  /** @internal */
  _implicitTrace: TraceHandle | null = null;

  private readonly startedMonotonic: number;
  private finished = false;

  constructor(
    tracer: AgentTracer,
    params: {
      traceId: string;
      spanId: string;
      parentSpanId: string | null;
      name: string;
      kind: SpanKind;
      input?: unknown;
      attributes?: Record<string, unknown>;
      model?: string;
    },
  ) {
    this.tracer = tracer;
    this.traceId = params.traceId;
    this.spanId = params.spanId;
    this.parentSpanId = params.parentSpanId;
    this.name = params.name;
    this.kind = params.kind;
    this.startedAt = new Date().toISOString();
    this.startedMonotonic = nowMs();
    this.input = tracer._prepareValue(params.input);
    const preparedAttrs = params.attributes ? tracer._prepareValue(params.attributes) : {};
    this.attributes =
      preparedAttrs && typeof preparedAttrs === "object" && !Array.isArray(preparedAttrs)
        ? (preparedAttrs as Record<string, unknown>)
        : {};
    this.model = params.model ?? null;
  }

  setInput(value: unknown): this {
    this.input = this.tracer._prepareValue(value);
    return this;
  }

  setOutput(value: unknown): this {
    this.output = this.tracer._prepareValue(value);
    return this;
  }

  setAttribute(key: string, value: unknown): this {
    this.attributes[key] = this.tracer._prepareValue(value);
    return this;
  }

  setModel(model: string): this {
    this.model = model;
    return this;
  }

  setPrompt(prompt: { name?: string; revision?: string }): this {
    if (prompt.name) this.attributes["prompt.name"] = prompt.name;
    if (prompt.revision) this.attributes["prompt.revision"] = prompt.revision;
    return this;
  }

  setUsage(usage: UsageOptions): this {
    if (usage.inputTokens != null) this.inputTokens = Math.trunc(usage.inputTokens);
    if (usage.outputTokens != null) this.outputTokens = Math.trunc(usage.outputTokens);
    if (usage.cacheReadTokens != null) this.cacheReadTokens = Math.trunc(usage.cacheReadTokens);
    if (usage.cacheCreationTokens != null) {
      this.cacheCreationTokens = Math.trunc(usage.cacheCreationTokens);
    }
    if (usage.reasoningTokens != null) this.reasoningTokens = Math.trunc(usage.reasoningTokens);
    if (usage.costUsd != null) this.costUsd = Number(usage.costUsd);
    return this;
  }

  markFirstToken(): this {
    if (this.ttftMs === null) {
      this.ttftMs = Math.round((nowMs() - this.startedMonotonic) * 1000) / 1000;
    }
    return this;
  }

  score(
    name: string,
    value: ScoreValue,
    options?: Omit<ScoreOptions, "traceId" | "spanId">,
  ): this {
    this.tracer.score(name, value, {
      ...options,
      traceId: this.traceId,
      spanId: this.spanId,
    });
    return this;
  }

  addEvent(name: string, attributes?: Record<string, unknown>): this {
    const prepared = attributes ? this.tracer._prepareValue(attributes) : {};
    this.events.push({
      name,
      timestamp: new Date().toISOString(),
      attributes:
        prepared && typeof prepared === "object" && !Array.isArray(prepared)
          ? (prepared as Record<string, unknown>)
          : {},
    });
    return this;
  }

  recordException(err: unknown): this {
    this.status = "error";
    const errObj = err instanceof Error ? err : new Error(String(err));
    const msg = this.tracer._prepareValue((errObj.message || String(err)).slice(0, 8000));
    const stack = errObj.stack
      ? this.tracer._prepareValue(errObj.stack.slice(0, 32000))
      : undefined;
    this.error = {
      type: errObj.name || "Error",
      message: typeof msg === "string" ? msg : String(msg),
      ...(stack !== undefined ? { stacktrace: typeof stack === "string" ? stack : String(stack) } : {}),
    };
    return this;
  }

  end(status?: "ok" | "error"): void {
    if (this.finished) return;
    this.finished = true;
    this.endedAt = new Date().toISOString();
    if (status !== undefined) {
      this.status = status;
    } else if (this.status === "running") {
      this.status = "ok";
    }
    this.tracer._finishSpan(this);
  }

  toPayload(partial = false): Record<string, unknown> {
    const base: Record<string, unknown> = {
      trace_id: this.traceId,
      span_id: this.spanId,
      parent_span_id: this.parentSpanId,
      name: this.name,
      kind: this.kind,
      status: partial ? "running" : this.status,
      started_at: this.startedAt,
    };
    const attrs = Object.keys(this.attributes).length > 0 ? this.attributes : null;
    if (partial) {
      return {
        ...base,
        input: this.input,
        attributes: attrs,
        model: this.model,
      };
    }
    return {
      ...base,
      ended_at: this.endedAt,
      input: this.input,
      output: this.output,
      attributes: attrs,
      events: this.events.length > 0 ? this.events : null,
      model: this.model,
      input_tokens: this.inputTokens,
      output_tokens: this.outputTokens,
      cache_read_tokens: this.cacheReadTokens,
      cache_creation_tokens: this.cacheCreationTokens,
      reasoning_tokens: this.reasoningTokens,
      ttft_ms: this.ttftMs,
      cost_usd: this.costUsd,
      error: this.error,
    };
  }
}

function normalizeGitInfo(git: TraceGitInfo): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  if (git.branch !== undefined) out.branch = git.branch;
  const baseBranch = git.baseBranch ?? git.base_branch;
  if (baseBranch !== undefined) out.base_branch = baseBranch;
  const commitSha = git.commitSha ?? git.commit_sha;
  if (commitSha !== undefined) out.commit_sha = commitSha;
  const diffUrl = git.diffUrl ?? git.diff_url;
  if (diffUrl !== undefined) out.diff_url = diffUrl;
  if (git.patch !== undefined) out.patch = git.patch;
  const filesChanged = git.filesChanged ?? git.files_changed;
  if (filesChanged !== undefined) out.files_changed = filesChanged;
  if (git.additions !== undefined) out.additions = git.additions;
  if (git.deletions !== undefined) out.deletions = git.deletions;
  return out;
}

function normalizeTestResults(results: TraceTestResults): Record<string, unknown> {
  const out: Record<string, unknown> = {
    status: results.status,
    passed: results.passed ?? 0,
    failed: results.failed ?? 0,
    skipped: results.skipped ?? 0,
  };
  const durationMs = results.durationMs ?? results.duration_ms;
  if (durationMs !== undefined) out.duration_ms = durationMs;
  const coveragePct = results.coveragePct ?? results.coverage_pct;
  if (coveragePct !== undefined) out.coverage_pct = coveragePct;
  const failedTests = results.failedTests ?? results.failed_tests;
  if (failedTests !== undefined) out.failed_tests = failedTests;
  if (results.command !== undefined) out.command = results.command;
  return out;
}

export class TraceHandle {
  private readonly tracer: AgentTracer;
  readonly traceId: string;
  readonly name: string;
  readonly sessionId?: string;
  readonly metadata?: Record<string, unknown>;
  readonly userId?: string;
  readonly tags?: string[];
  readonly environment?: string;
  readonly release?: string;
  git?: Record<string, unknown>;
  testResults?: Record<string, unknown>;
  status: "running" | "ok" | "error" | null = null;

  constructor(tracer: AgentTracer, traceId: string, name: string, options?: TraceOptions) {
    this.tracer = tracer;
    this.traceId = traceId;
    this.name = name;
    this.sessionId = options?.sessionId;
    this.metadata = options?.metadata;
    this.userId = options?.userId;
    this.tags = options?.tags ? [...options.tags] : undefined;
    this.environment = options?.environment;
    this.release = options?.release;
    this.git = options?.git ? normalizeGitInfo(options.git) : undefined;
    this.testResults = options?.testResults ? normalizeTestResults(options.testResults) : undefined;
  }

  setGitInfo(git: TraceGitInfo): this {
    this.git = { ...(this.git ?? {}), ...normalizeGitInfo(git) };
    return this;
  }

  setTestResults(results: TraceTestResults): this {
    this.testResults = normalizeTestResults(results);
    return this;
  }

  score(
    name: string,
    value: ScoreValue,
    options?: Omit<ScoreOptions, "traceId" | "spanId">,
  ): this {
    this.tracer.score(name, value, { ...options, traceId: this.traceId });
    return this;
  }

  toPayload(): Record<string, unknown> {
    const payload: Record<string, unknown> = {
      trace_id: this.traceId,
      name: this.name,
    };
    if (this.sessionId !== undefined) payload.session_id = this.sessionId;
    if (this.metadata !== undefined) {
      payload.metadata = this.tracer._prepareValue(this.metadata);
    }
    if (this.git !== undefined) {
      payload.git = this.tracer._prepareValue(this.git);
    }
    if (this.testResults !== undefined) {
      payload.test_results = this.tracer._prepareValue(this.testResults);
    }
    if (this.userId !== undefined) payload.user_id = this.userId;
    if (this.tags !== undefined) payload.tags = this.tags;
    if (this.environment !== undefined) payload.environment = this.environment;
    if (this.release !== undefined) payload.release = this.release;
    if (this.status !== null) payload.status = this.status;
    return payload;
  }
}

// ------------------------------------------------------------------ Datasets

export interface DatasetItem {
  caseId?: string;
  id: string;
  input: unknown;
  expectedOutput?: unknown;
  metadata?: Record<string, unknown> | null;
}

export interface DatasetItemInput {
  caseId?: string;
  input: unknown;
  expectedOutput?: unknown;
  expected_output?: unknown;
  metadata?: Record<string, unknown> | null;
}

export interface Dataset {
  id: string;
  name: string;
  description?: string | null;
  items: DatasetItem[];
}

const DATASET_PAGE = 500;

export class DatasetsClient {
  private readonly api: ApiClient;

  constructor(api: ApiClient) {
    this.api = api;
  }

  async list(): Promise<Dataset[]> {
    const rows = await this.api.get<Array<{ id: string; name: string; description?: string | null }>>(
      "/v1/datasets",
    );
    return rows.map((d) => ({
      id: d.id,
      name: d.name,
      description: d.description ?? null,
      items: [],
    }));
  }

  async create(name: string, description?: string | null): Promise<Dataset> {
    const data = await this.api.post<{ id: string; name: string; description?: string | null }>(
      "/v1/datasets",
      { name, description: description ?? null },
    );
    return {
      id: data.id,
      name: data.name,
      description: data.description ?? null,
      items: [],
    };
  }

  async get(name: string): Promise<Dataset> {
    const path = `/v1/datasets/${encodeURIComponent(name)}`;
    let offset = 0;
    let dataset: Dataset | null = null;
    while (true) {
      const data = await this.api.get<{
        id: string;
        name: string;
        description?: string | null;
        item_count: number;
        items: Array<{
          id: string;
          input: unknown;
          expected_output?: unknown;
          meta?: Record<string, unknown> | null;
        }>;
      }>(path, { limit: DATASET_PAGE, offset });
      if (!dataset) {
        dataset = {
          id: data.id,
          name: data.name,
          description: data.description ?? null,
          items: [],
        };
      }
      for (const item of data.items) {
        dataset.items.push({
          id: item.id,
          input: item.input,
          expectedOutput: item.expected_output ?? null,
          metadata: item.meta ?? null,
        });
      }
      offset += data.items.length;
      if (data.items.length === 0 || offset >= data.item_count) {
        return dataset;
      }
    }
  }

  async addItems(name: string, items: DatasetItemInput[]): Promise<number> {
    const payload = items.map((item) => ({
      input: safeJson(item.input),
      expected_output: safeJson(item.expectedOutput ?? item.expected_output ?? null),
      metadata: safeJson(item.metadata ?? null),
    }));
    let added = 0;
    const path = `/v1/datasets/${encodeURIComponent(name)}/items`;
    for (let start = 0; start < payload.length; start += DATASET_PAGE) {
      const res = await this.api.post<unknown[]>(path, {
        items: payload.slice(start, start + DATASET_PAGE),
      });
      added += res.length;
    }
    return added;
  }
}

// --------------------------------------------------------------- Experiments

export interface LocalEvaluatorContext {
  input: unknown;
  output: unknown;
  expected: unknown;
  metadata: Record<string, unknown> | null | undefined;
}

export type LocalEvaluatorReturn =
  | ScoreValue
  | { value: ScoreValue; comment?: string }
  | null
  | undefined;

export interface LocalEvaluator {
  config?: Record<string, unknown>;
  name: string;
  fn: (ctx: LocalEvaluatorContext) => LocalEvaluatorReturn | Promise<LocalEvaluatorReturn>;
}

export interface ExperimentOptions {
  dataset: string | Dataset | DatasetItemInput[];
  task: (input: unknown) => unknown | Promise<unknown>;
  evaluators?: LocalEvaluator[];
  serverEvaluators?: string[];
  concurrency?: number;
  metadata?: Record<string, unknown>;
  description?: string;
  wait?: boolean;
  timeoutMs?: number;
  uiBaseUrl?: string;
}

export interface ExperimentItemResult {
  input: unknown;
  expectedOutput: unknown;
  output: unknown;
  error: string | null;
  traceId: string | null;
  latencyMs: number;
  scores: Array<{ name: string; value: ScoreValue; comment?: string }>;
}

export interface ExperimentResult {
  id: string;
  name: string;
  status: string;
  url: string;
  scores: Record<string, number | null>;
  summary: Record<string, unknown>;
  items: ExperimentItemResult[];
  errorCount: number;
}

const EXPERIMENT_UPLOAD_BATCH = 200;

// --------------------------------------------------------------- AgentTracer

export interface AgentTracerOptions {
  apiKey?: string;
  baseUrl?: string;
  flushIntervalMs?: number;
  maxBatchSize?: number;
  maxQueueSize?: number;
  maxRetries?: number;
  timeoutMs?: number;
  exporter?: ExporterLike;
  environment?: string;
  release?: string;
  uiBaseUrl?: string;
  redact?: boolean | RedactorFn;
  fetch?: typeof globalThis.fetch;
}

export interface InstrumentationHandle {
  uninstrument(): void;
}

export class AgentTracer {
  readonly environment?: string;
  readonly release?: string;
  readonly uiBaseUrl?: string;
  readonly datasets: DatasetsClient;
  /** @internal */
  readonly _api: ApiClient;
  /** @internal */
  readonly _exporter: ExporterLike;
  private readonly redactor: RedactorFn | null;

  constructor(options: AgentTracerOptions = {}) {
    this.environment = options.environment ?? readEnv("AGENT_TRACER_ENVIRONMENT");
    this.release = options.release ?? readEnv("AGENT_TRACER_RELEASE");
    this.uiBaseUrl = options.uiBaseUrl ?? readEnv("AGENT_TRACER_UI_URL");

    if (options.redact === true) {
      this.redactor = defaultRedactor;
    } else if (typeof options.redact === "function") {
      this.redactor = options.redact;
    } else {
      this.redactor = null;
    }

    const apiKey = options.apiKey ?? readEnv("AGENT_TRACER_API_KEY");
    const baseUrl =
      options.baseUrl ?? readEnv("AGENT_TRACER_BASE_URL") ?? "http://localhost:8000";

    this._api = new ApiClient(baseUrl, apiKey, {
      timeoutMs: options.timeoutMs,
      fetch: options.fetch,
    });
    this.datasets = new DatasetsClient(this._api);

    if (options.exporter) {
      this._exporter = options.exporter;
    } else if (apiKey) {
      this._exporter = new BatchExporter({
        baseUrl,
        apiKey,
        flushIntervalMs: options.flushIntervalMs,
        maxBatchSize: options.maxBatchSize,
        maxQueueSize: options.maxQueueSize,
        maxRetries: options.maxRetries,
        timeoutMs: options.timeoutMs,
        fetch: options.fetch,
      });
    } else {
      console.warn(
        "agent-tracer: no API key configured (AGENT_TRACER_API_KEY) — tracing disabled",
      );
      this._exporter = new NoopExporter();
    }
  }

  /** @internal */
  _prepareValue(value: unknown): unknown {
    const prepared = safeJson(value);
    if (!this.redactor || prepared === null) return prepared;
    return safeJson(this.redactor(prepared));
  }

  /** @internal */
  _finishSpan(span: SpanHandle): void {
    this._exporter.enqueueSpan(span.toPayload(false));
    if (span._implicitTrace && span.parentSpanId === null) {
      span._implicitTrace.status = span.status === "error" ? "error" : "ok";
      this._exporter.enqueueTrace(span._implicitTrace.toPayload());
    }
  }

  /** @internal Open a span without automatic closure (used by streaming instrumentors). */
  _startSpan(name: string, options: SpanOptions = {}): SpanHandle {
    const ctx = getContext<TraceHandle, SpanHandle>();
    let trace = ctx.trace;
    let implicitTrace: TraceHandle | null = null;
    if (!trace) {
      trace = new TraceHandle(this, newTraceId(), name, {
        environment: this.environment,
        release: this.release,
      });
      this._exporter.enqueueTrace(trace.toPayload());
      implicitTrace = trace;
    }
    const span = new SpanHandle(this, {
      traceId: trace.traceId,
      spanId: newSpanId(),
      parentSpanId: ctx.span ? ctx.span.spanId : null,
      name,
      kind: options.kind ?? "CHAIN",
      input: options.input,
      attributes: options.attributes,
      model: options.model,
    });
    span._implicitTrace = implicitTrace;
    this._exporter.enqueueSpan(span.toPayload(true));
    return span;
  }

  // ------------------------------------------------------------------ traces

  trace<T>(name: string, fn: (trace: TraceHandle) => T): T;
  trace<T>(name: string, options: TraceOptions, fn: (trace: TraceHandle) => T): T;
  trace<T>(
    name: string,
    optionsOrFn: TraceOptions | ((trace: TraceHandle) => T),
    maybeFn?: (trace: TraceHandle) => T,
  ): T {
    const options = typeof optionsOrFn === "function" ? {} : optionsOrFn;
    const fn = typeof optionsOrFn === "function" ? optionsOrFn : maybeFn!;

    const handle = new TraceHandle(this, options.traceId ?? newTraceId(), name, {
      ...options,
      environment: options.environment ?? this.environment,
      release: options.release ?? this.release,
    });
    this._exporter.enqueueTrace(handle.toPayload());

    const finalizeOk = () => {
      if (handle.status === null) handle.status = "ok";
      this._exporter.enqueueTrace(handle.toPayload());
    };
    const finalizeErr = () => {
      handle.status = "error";
      this._exporter.enqueueTrace(handle.toPayload());
    };

    return runWithContext({ trace: handle, span: null }, () => {
      try {
        const result = fn(handle);
        if (result && typeof (result as unknown as PromiseLike<unknown>).then === "function") {
          return (result as unknown as Promise<unknown>).then(
            (val) => {
              finalizeOk();
              return val;
            },
            (err) => {
              finalizeErr();
              throw err;
            },
          ) as unknown as T;
        }
        finalizeOk();
        return result;
      } catch (err) {
        finalizeErr();
        throw err;
      }
    });
  }

  // ------------------------------------------------------------------- spans

  span<T>(name: string, fn: (span: SpanHandle) => T): T;
  span<T>(name: string, options: SpanOptions, fn: (span: SpanHandle) => T): T;
  span<T>(
    name: string,
    optionsOrFn: SpanOptions | ((span: SpanHandle) => T),
    maybeFn?: (span: SpanHandle) => T,
  ): T {
    const options = typeof optionsOrFn === "function" ? {} : optionsOrFn;
    const fn = typeof optionsOrFn === "function" ? optionsOrFn : maybeFn!;

    const ctx = getContext<TraceHandle, SpanHandle>();
    let trace = ctx.trace;
    let implicitTrace: TraceHandle | null = null;
    if (!trace) {
      trace = new TraceHandle(this, newTraceId(), name, {
        environment: this.environment,
        release: this.release,
      });
      this._exporter.enqueueTrace(trace.toPayload());
      implicitTrace = trace;
    }

    const handle = new SpanHandle(this, {
      traceId: trace.traceId,
      spanId: newSpanId(),
      parentSpanId: ctx.span ? ctx.span.spanId : null,
      name,
      kind: options.kind ?? "CHAIN",
      input: options.input,
      attributes: options.attributes,
      model: options.model,
    });
    handle._implicitTrace = implicitTrace;
    this._exporter.enqueueSpan(handle.toPayload(true));

    return runWithContext({ trace, span: handle }, () => {
      try {
        const result = fn(handle);
        if (result && typeof (result as unknown as PromiseLike<unknown>).then === "function") {
          return (result as unknown as Promise<unknown>).then(
            (val) => {
              handle.end();
              return val;
            },
            (err) => {
              handle.recordException(err);
              handle.end("error");
              throw err;
            },
          ) as unknown as T;
        }
        handle.end();
        return result;
      } catch (err) {
        handle.recordException(err);
        handle.end("error");
        throw err;
      }
    });
  }

  agent<T>(name: string, fn: (span: SpanHandle) => T): T;
  agent<T>(name: string, options: Omit<SpanOptions, "kind">, fn: (span: SpanHandle) => T): T;
  agent<T>(
    name: string,
    optionsOrFn: Omit<SpanOptions, "kind"> | ((span: SpanHandle) => T),
    maybeFn?: (span: SpanHandle) => T,
  ): T {
    if (typeof optionsOrFn === "function") {
      return this.span(name, { kind: "AGENT" }, optionsOrFn);
    }
    return this.span(name, { ...optionsOrFn, kind: "AGENT" }, maybeFn!);
  }

  tool<T>(name: string, fn: (span: SpanHandle) => T): T;
  tool<T>(name: string, options: Omit<SpanOptions, "kind">, fn: (span: SpanHandle) => T): T;
  tool<T>(
    name: string,
    optionsOrFn: Omit<SpanOptions, "kind"> | ((span: SpanHandle) => T),
    maybeFn?: (span: SpanHandle) => T,
  ): T {
    if (typeof optionsOrFn === "function") {
      return this.span(name, { kind: "TOOL" }, optionsOrFn);
    }
    return this.span(name, { ...optionsOrFn, kind: "TOOL" }, maybeFn!);
  }

  chain<T>(name: string, fn: (span: SpanHandle) => T): T;
  chain<T>(name: string, options: Omit<SpanOptions, "kind">, fn: (span: SpanHandle) => T): T;
  chain<T>(
    name: string,
    optionsOrFn: Omit<SpanOptions, "kind"> | ((span: SpanHandle) => T),
    maybeFn?: (span: SpanHandle) => T,
  ): T {
    if (typeof optionsOrFn === "function") {
      return this.span(name, { kind: "CHAIN" }, optionsOrFn);
    }
    return this.span(name, { ...optionsOrFn, kind: "CHAIN" }, maybeFn!);
  }

  retriever<T>(name: string, fn: (span: SpanHandle) => T): T;
  retriever<T>(name: string, options: Omit<SpanOptions, "kind">, fn: (span: SpanHandle) => T): T;
  retriever<T>(
    name: string,
    optionsOrFn: Omit<SpanOptions, "kind"> | ((span: SpanHandle) => T),
    maybeFn?: (span: SpanHandle) => T,
  ): T {
    if (typeof optionsOrFn === "function") {
      return this.span(name, { kind: "RETRIEVER" }, optionsOrFn);
    }
    return this.span(name, { ...optionsOrFn, kind: "RETRIEVER" }, maybeFn!);
  }

  llm<T>(model: string, fn: (span: SpanHandle) => T): T;
  llm<T>(model: string, options: LlmSpanOptions, fn: (span: SpanHandle) => T): T;
  llm<T>(
    model: string,
    optionsOrFn: LlmSpanOptions | ((span: SpanHandle) => T),
    maybeFn?: (span: SpanHandle) => T,
  ): T {
    const options = typeof optionsOrFn === "function" ? {} : optionsOrFn;
    const fn = typeof optionsOrFn === "function" ? optionsOrFn : maybeFn!;
    let input = options.input;
    if (input === undefined && (options.messages !== undefined || options.system !== undefined)) {
      const chatInput: Record<string, unknown> = { messages: options.messages ?? [] };
      if (options.system !== undefined) chatInput.system = options.system;
      input = chatInput;
    }
    const attrs: Record<string, unknown> = { ...(options.attributes ?? {}) };
    if (options.promptName) attrs["prompt.name"] = options.promptName;
    if (options.promptRevision) attrs["prompt.revision"] = options.promptRevision;
    return this.span(
      options.name ?? model,
      {
        kind: "LLM",
        model,
        input,
        attributes: Object.keys(attrs).length > 0 ? attrs : undefined,
      },
      fn,
    );
  }

  // ----------------------------------------------------------------- observe

  observe<TArgs extends unknown[], TReturn>(
    fn: (...args: TArgs) => TReturn,
    options: ObserveOptions = {},
  ): (...args: TArgs) => TReturn {
    const spanName = options.name ?? (fn.name || "span");
    const kind = options.kind ?? "CHAIN";
    const captureArgs = options.captureArgs ?? true;
    const captureResult = options.captureResult ?? true;
    const tracer = this;

    return function observed(this: unknown, ...args: TArgs): TReturn {
      const input = captureArgs
        ? args.length === 1
          ? args[0]
          : args.length > 1
            ? args
            : null
        : null;

      // Support async generators by streaming chunks while keeping the span open.
      if (fn.constructor?.name === "AsyncGeneratorFunction") {
        const span = tracer._startSpan(spanName, { kind, input });
        const rawIter = (fn as unknown as (...a: TArgs) => AsyncGenerator<unknown>).apply(this, args);
        const wrapped = (async function* () {
          const chunks: unknown[] = [];
          let chars = 0;
          let allStrings = true;
          let truncated = false;
          try {
            for await (const chunk of rawIter) {
              span.markFirstToken();
              if (captureResult && !truncated) {
                if (typeof chunk === "string") {
                  if (chars + chunk.length > MAX_VALUE_BYTES) {
                    chunks.push(chunk.slice(0, Math.max(0, MAX_VALUE_BYTES - chars)));
                    truncated = true;
                  } else {
                    chunks.push(chunk);
                    chars += chunk.length;
                  }
                } else {
                  allStrings = false;
                  const est = JSON.stringify(chunk)?.length ?? 32;
                  if (chars + est > MAX_VALUE_BYTES) {
                    truncated = true;
                  } else {
                    chunks.push(chunk);
                    chars += est;
                  }
                }
              }
              yield chunk;
            }
            if (captureResult && (chunks.length > 0 || truncated)) {
              if (allStrings) {
                const joined = (chunks as string[]).join("");
                span.setOutput(truncated ? { _truncated: true, preview: joined } : joined);
              } else {
                span.setOutput(truncated ? { _truncated: true, chunks } : chunks);
              }
            }
            span.end();
          } catch (err) {
            span.recordException(err);
            span.end("error");
            throw err;
          }
        })();
        return wrapped as unknown as TReturn;
      }

      return tracer.span(spanName, { kind, input }, (span) => {
        const res = fn.apply(this, args);
        if (res && typeof (res as unknown as PromiseLike<unknown>).then === "function") {
          return (res as unknown as Promise<unknown>).then((val) => {
            if (captureResult) span.setOutput(val);
            return val;
          }) as unknown as TReturn;
        }
        if (captureResult) span.setOutput(res);
        return res;
      });
    };
  }

  // ------------------------------------------------------------------ scores

  score(name: string, value: ScoreValue, options: ScoreOptions = {}): void {
    let traceId = options.traceId;
    if (!traceId) {
      const active = getContext<TraceHandle, SpanHandle>().trace;
      if (!active) {
        console.warn(`agent-tracer: score(${JSON.stringify(name)}) outside a trace was dropped`);
        return;
      }
      traceId = active.traceId;
    }
    const payload: Record<string, unknown> = { trace_id: traceId, name, value };
    if (options.spanId !== undefined) payload.span_id = options.spanId;
    if (options.comment !== undefined) {
      const prepared = this._prepareValue(options.comment);
      payload.comment = typeof prepared === "string" ? prepared : String(prepared);
    }
    if (options.metadata !== undefined) {
      payload.metadata = this._prepareValue(options.metadata);
    }
    if (options.externalId !== undefined) payload.external_id = options.externalId;
    this._exporter.enqueueScore(payload);
  }

  // ------------------------------------------------------------- experiments

  async experiment(name: string, options: ExperimentOptions): Promise<ExperimentResult> {
    let datasetName: string | null = null;
    let items: DatasetItem[];

    if (typeof options.dataset === "string") {
      const fetched = await this.datasets.get(options.dataset);
      datasetName = fetched.name;
      items = fetched.items;
    } else if (Array.isArray(options.dataset)) {
      items = options.dataset.map((raw) => ({
        id: "",
        caseId: raw.caseId,
        input: raw.input,
        expectedOutput: raw.expectedOutput ?? raw.expected_output ?? null,
        metadata: raw.metadata ?? null,
      }));
    } else {
      datasetName = options.dataset.name;
      items = options.dataset.items;
    }

    if (items.length === 0) {
      throw new Error("The dataset has no items");
    }

    const created = await this._api.post<{ id: string; status: string }>("/v1/experiments", {
      name,
      description: options.description ?? null,
      dataset: datasetName,
      evaluators: options.serverEvaluators ?? [],
      local_evaluators: (options.evaluators ?? []).map(({ name, config }) => ({
        name, config: this._prepareValue(config ?? null),
      })),
      metadata: options.metadata ?? null,
    });
    const experimentId = created.id;

    const concurrency = Math.max(1, Math.floor(options.concurrency ?? 4));
    const localEvaluators = options.evaluators ?? [];
    const results: ExperimentItemResult[] = new Array(items.length);
    let cursor = 0;

    const runOne = async (item: DatasetItem): Promise<ExperimentItemResult> => {
      const started = nowMs();
      let output: unknown = null;
      let error: string | null = null;
      let traceId: string | null = null;
      try {
        await this.trace(
          name,
          {
            environment: "experiment",
            metadata: { experiment_id: experimentId, dataset_item_id: item.id || null },
          },
          async (trace) => {
            traceId = trace.traceId;
            await this.span("task", { kind: "CHAIN", input: item.input }, async (span) => {
              output = await options.task(item.input);
              span.setOutput(output);
            });
          },
        );
      } catch (err) {
        const e = err instanceof Error ? `${err.name}: ${err.message}` : String(err);
        error = e.slice(0, 8000);
      }
      const scores: Array<{ name: string; value: ScoreValue; comment?: string }> = [];
      if (error === null) {
        for (const ev of localEvaluators) {
          try {
            const raw = await ev.fn({
              input: item.input,
              output,
              expected: item.expectedOutput,
              metadata: item.metadata,
            });
            if (raw === null || raw === undefined) continue;
            if (typeof raw === "object" && "value" in raw) {
              scores.push({
                name: ev.name,
                value: raw.value,
                ...(raw.comment !== undefined ? { comment: raw.comment } : {}),
              });
            } else {
              scores.push({ name: ev.name, value: raw });
            }
          } catch (err) {
            console.warn(
              `agent-tracer: evaluator ${ev.name} failed: ${err instanceof Error ? err.message : String(err)}`,
            );
          }
        }
      }
      return {
        input: item.input,
        expectedOutput: item.expectedOutput,
        output: this._prepareValue(output),
        error: error !== null ? String(this._prepareValue(error)) : null,
        traceId,
        latencyMs: Math.round((nowMs() - started) * 1000) / 1000,
        scores,
      };
    };

    const workers = Array.from({ length: Math.min(concurrency, items.length) }, async () => {
      while (cursor < items.length) {
        const idx = cursor++;
        results[idx] = await runOne(items[idx]!);
      }
    });
    await Promise.all(workers);

    await this.flush();

    const uploadPayload = items.map((item, idx) => {
      const r = results[idx]!;
      return {
        case_id: item.caseId,
        case_metadata: this._prepareValue(item.metadata ?? null),
        dataset_item_id: item.id || null,
        input: this._prepareValue(r.input),
        expected_output: this._prepareValue(r.expectedOutput),
        output: r.output,
        error: r.error,
        trace_id: r.traceId,
        latency_ms: r.latencyMs,
        scores: r.scores,
      };
    });

    for (let start = 0; start < uploadPayload.length; start += EXPERIMENT_UPLOAD_BATCH) {
      await this._api.post(`/v1/experiments/${experimentId}/items`, {
        items: uploadPayload.slice(start, start + EXPERIMENT_UPLOAD_BATCH),
      });
    }

    let state = await this._api.post<{
      id: string;
      status: string;
      summary?: { scores?: Record<string, { mean?: number | null }> } & Record<string, unknown>;
    }>(`/v1/experiments/${experimentId}/complete`, {});

    const wait = options.wait ?? true;
    const deadline = Date.now() + (options.timeoutMs ?? 600_000);
    while (wait && state.status !== "completed" && state.status !== "failed") {
      if (Date.now() >= deadline) break;
      await new Promise((resolve) => setTimeout(resolve, 1000));
      state = await this._api.get(`/v1/experiments/${experimentId}`);
    }

    const summary = state.summary ?? {};
    const scoreMap: Record<string, number | null> = {};
    const rawScores = (summary.scores ?? {}) as Record<string, { mean?: number | null }>;
    for (const [k, v] of Object.entries(rawScores)) {
      scoreMap[k] = v?.mean ?? null;
    }

    const resolvedUi = options.uiBaseUrl ?? this.uiBaseUrl;
    const url = resolvedUi
      ? `${resolvedUi.replace(/\/+$/, "")}/experiments/${experimentId}`
      : `${this._api.baseUrl}/api/experiments/${experimentId}`;

    return {
      id: experimentId,
      name,
      status: state.status,
      url,
      scores: scoreMap,
      summary,
      items: results,
      errorCount: results.filter((r) => r.error !== null).length,
    };
  }

  // ------------------------------------------------------- instrumentation

  instrumentOpenAI(client: unknown): InstrumentationHandle {
    return _instrumentOpenAI(this, client);
  }

  instrumentAnthropic(client: unknown): InstrumentationHandle {
    return _instrumentAnthropic(this, client);
  }

  // -------------------------------------------------------------- plumbing

  flush(timeoutMs = 10_000): Promise<boolean> {
    return this._exporter.flush(timeoutMs);
  }

  shutdown(timeoutMs = 10_000): Promise<void> {
    return this._exporter.shutdown(timeoutMs);
  }
}

export function currentTrace(): TraceHandle | null {
  return getContext<TraceHandle, SpanHandle>().trace;
}

export function currentSpan(): SpanHandle | null {
  return getContext<TraceHandle, SpanHandle>().span;
}
