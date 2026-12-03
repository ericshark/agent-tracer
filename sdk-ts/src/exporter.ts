/**
 * Background batching exporter with chunking, 429/5xx retries honoring Retry-After,
 * bounded queue, non-deadlocking flush(), and graceful shutdown().
 */

export const MAX_SERVER_BATCH_SIZE = 1000;
const MAX_RETRY_AFTER_MS = 10_000;

export interface ExporterLike {
  enqueueSpan(spanPayload: Record<string, unknown>): void;
  enqueueTrace(tracePayload: Record<string, unknown>): void;
  enqueueScore(scorePayload: Record<string, unknown>): void;
  flush(timeoutMs?: number): Promise<boolean>;
  shutdown(timeoutMs?: number): Promise<void>;
}

export interface BatchExporterOptions {
  baseUrl: string;
  apiKey: string;
  flushIntervalMs?: number;
  maxBatchSize?: number;
  maxQueueSize?: number;
  maxRetries?: number;
  timeoutMs?: number;
  fetch?: typeof globalThis.fetch;
  sleep?: (ms: number) => Promise<void>;
}

type QueueItem =
  | { kind: "span"; data: Record<string, unknown> }
  | { kind: "trace"; data: Record<string, unknown> }
  | { kind: "score"; data: Record<string, unknown> };

function unrefTimer(timer: unknown): void {
  if (timer && typeof (timer as { unref?: () => void }).unref === "function") {
    (timer as { unref: () => void }).unref();
  }
}

function defaultSleep(ms: number): Promise<void> {
  return new Promise((resolve) => {
    unrefTimer(setTimeout(resolve, ms));
  });
}

export class BatchExporter implements ExporterLike {
  private readonly endpoint: string;
  private readonly headers: Record<string, string>;
  private readonly maxBatchSize: number;
  private readonly maxQueueSize: number;
  private readonly maxRetries: number;
  private readonly timeoutMs: number;
  private readonly fetchImpl: typeof globalThis.fetch;
  private readonly sleepImpl: (ms: number) => Promise<void>;

  private queue: QueueItem[] = [];
  private stopped = false;
  private timer: ReturnType<typeof setInterval> | null = null;
  private activeDrain: Promise<void> | null = null;

  constructor(options: BatchExporterOptions) {
    this.endpoint = options.baseUrl.replace(/\/+$/, "") + "/v1/ingest";
    this.headers = {
      Authorization: `Bearer ${options.apiKey}`,
      "Content-Type": "application/json",
    };
    const requestedBatch = Math.floor(options.maxBatchSize ?? 100);
    this.maxBatchSize = Math.max(1, Math.min(requestedBatch, MAX_SERVER_BATCH_SIZE));
    this.maxQueueSize = Math.max(1, Math.floor(options.maxQueueSize ?? 10_000));
    this.maxRetries = Math.max(0, Math.floor(options.maxRetries ?? 3));
    this.timeoutMs = options.timeoutMs ?? 10_000;
    this.fetchImpl = options.fetch ?? globalThis.fetch.bind(globalThis);
    this.sleepImpl = options.sleep ?? defaultSleep;

    const intervalMs = options.flushIntervalMs ?? 500;
    if (intervalMs > 0) {
      this.timer = setInterval(() => {
        if (this.queue.length > 0 && !this.activeDrain) {
          void this.drainQueue();
        }
      }, intervalMs);
      unrefTimer(this.timer);
    }
  }

  enqueueSpan(spanPayload: Record<string, unknown>): void {
    this.enqueue({ kind: "span", data: spanPayload });
  }

  enqueueTrace(tracePayload: Record<string, unknown>): void {
    this.enqueue({ kind: "trace", data: tracePayload });
  }

  enqueueScore(scorePayload: Record<string, unknown>): void {
    this.enqueue({ kind: "score", data: scorePayload });
  }

  private enqueue(item: QueueItem): void {
    if (this.stopped) return;
    if (this.queue.length >= this.maxQueueSize) {
      console.warn("agent-tracer: export queue full, dropping telemetry");
      return;
    }
    this.queue.push(item);
    if (this.queue.length >= this.maxBatchSize && !this.activeDrain) {
      void this.drainQueue();
    }
  }

  async flush(timeoutMs = 10_000): Promise<boolean> {
    if (this.stopped && this.queue.length === 0 && !this.activeDrain) {
      return true;
    }
    const work = (async () => {
      // Wait for any in-flight drain, then drain everything currently queued.
      if (this.activeDrain) {
        await this.activeDrain;
      }
      if (this.queue.length > 0) {
        await this.drainQueue();
      }
    })();

    if (timeoutMs <= 0) {
      await work;
      return true;
    }

    let timerId: ReturnType<typeof setTimeout> | undefined;
    const timeoutPromise = new Promise<boolean>((resolve) => {
      timerId = setTimeout(() => resolve(false), timeoutMs);
      unrefTimer(timerId);
    });

    try {
      const done = await Promise.race([work.then(() => true), timeoutPromise]);
      return done;
    } finally {
      if (timerId !== undefined) clearTimeout(timerId);
    }
  }

  async shutdown(timeoutMs = 10_000): Promise<void> {
    if (this.stopped) return;
    this.stopped = true;
    if (this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
    await this.flush(timeoutMs);
  }

  private drainQueue(): Promise<void> {
    if (this.activeDrain) return this.activeDrain;
    const promise = (async () => {
      while (this.queue.length > 0) {
        const batch = this.queue.splice(0, this.queue.length);
        await this.sendItems(batch);
      }
    })().finally(() => {
      if (this.activeDrain === promise) {
        this.activeDrain = null;
      }
    });
    this.activeDrain = promise;
    return promise;
  }

  private async sendItems(items: QueueItem[]): Promise<void> {
    const spans: Record<string, unknown>[] = [];
    const tracesById = new Map<string, Record<string, unknown>>();
    const scores: Record<string, unknown>[] = [];

    for (const item of items) {
      if (item.kind === "span") {
        spans.push(item.data);
      } else if (item.kind === "score") {
        scores.push(item.data);
      } else {
        const tid = String(item.data.trace_id ?? "");
        const prev = tracesById.get(tid);
        tracesById.set(tid, prev ? { ...prev, ...item.data } : { ...item.data });
      }
    }

    const traces = Array.from(tracesById.values());
    const limit = this.maxBatchSize;
    if (traces.length + spans.length + scores.length <= limit) {
      const body: Record<string, unknown> = { traces, spans };
      if (scores.length > 0) body.scores = scores;
      await this.postBatch(body);
      return;
    }

    const ordered: QueueItem[] = [
      ...traces.map((data): QueueItem => ({ kind: "trace", data })),
      ...spans.map((data): QueueItem => ({ kind: "span", data })),
      ...scores.map((data): QueueItem => ({ kind: "score", data })),
    ];
    for (let start = 0; start < ordered.length; start += limit) {
      const slice = ordered.slice(start, start + limit);
      const chunkTraces: Record<string, unknown>[] = [];
      const chunkSpans: Record<string, unknown>[] = [];
      const chunkScores: Record<string, unknown>[] = [];
      for (const entry of slice) {
        if (entry.kind === "trace") chunkTraces.push(entry.data);
        else if (entry.kind === "span") chunkSpans.push(entry.data);
        else chunkScores.push(entry.data);
      }
      const body: Record<string, unknown> = { traces: chunkTraces, spans: chunkSpans };
      if (chunkScores.length > 0) body.scores = chunkScores;
      await this.postBatch(body);
    }
  }

  private retryDelayMs(backoffMs: number, retryAfterHeader: string | null): number {
    if (retryAfterHeader) {
      const parsed = Number.parseFloat(retryAfterHeader.trim());
      if (Number.isFinite(parsed) && parsed >= 0) {
        return Math.min(parsed * 1000, MAX_RETRY_AFTER_MS);
      }
    }
    const jitter = 0.8 + Math.random() * 0.4;
    return Math.min(MAX_RETRY_AFTER_MS, backoffMs * jitter);
  }

  async postBatch(body: Record<string, unknown>): Promise<void> {
    let backoffMs = 500;
    for (let attempt = 0; attempt <= this.maxRetries; attempt++) {
      let retryAfter: string | null = null;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), this.timeoutMs);
      unrefTimer(timer);
      try {
        const res = await this.fetchImpl(this.endpoint, {
          method: "POST",
          headers: this.headers,
          body: JSON.stringify(body),
          signal: controller.signal,
        });
        if (res.status < 400) {
          return;
        }
        if (res.status === 429) {
          retryAfter = res.headers.get("Retry-After");
          console.warn(`agent-tracer: collector rate-limited batch (429, attempt ${attempt + 1})`);
        } else if (res.status >= 400 && res.status < 500) {
          const text = await res.text().catch(() => "");
          console.warn(
            `agent-tracer: collector rejected batch (${res.status}): ${text.slice(0, 500)}`,
          );
          return; // non-retryable 4xx
        } else {
          console.warn(
            `agent-tracer: collector error ${res.status} (attempt ${attempt + 1})`,
          );
        }
      } catch (err) {
        console.warn(
          `agent-tracer: export failed (${err instanceof Error ? err.message : String(err)}, attempt ${attempt + 1})`,
        );
      } finally {
        clearTimeout(timer);
      }
      if (attempt < this.maxRetries) {
        await this.sleepImpl(this.retryDelayMs(backoffMs, retryAfter));
        backoffMs = Math.min(backoffMs * 2, 5000);
      }
    }
    console.error(`agent-tracer: dropping batch after ${this.maxRetries + 1} attempts`);
  }
}

export class NoopExporter implements ExporterLike {
  enqueueSpan(): void {}
  enqueueTrace(): void {}
  enqueueScore(): void {}
  async flush(): Promise<boolean> {
    return true;
  }
  async shutdown(): Promise<void> {}
}
