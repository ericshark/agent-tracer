import { describe, expect, it } from "vitest";

import { BatchExporter } from "../src/index.js";

describe("BatchExporter", () => {
  it("chunks large batches into requests of at most maxBatchSize", async () => {
    const sent: Array<{ traces: unknown[]; spans: unknown[]; scores?: unknown[] }> = [];
    const mockFetch: typeof globalThis.fetch = async (_url, init) => {
      sent.push(JSON.parse(String(init?.body)));
      return new Response(JSON.stringify({ accepted_traces: 0, accepted_spans: 0 }), {
        status: 200,
      });
    };

    const exporter = new BatchExporter({
      baseUrl: "http://collector.invalid",
      apiKey: "at_test",
      flushIntervalMs: 0,
      maxBatchSize: 3,
      fetch: mockFetch,
      sleep: async () => {},
    });

    exporter.enqueueTrace({ trace_id: "a".repeat(32), name: "t1" });
    exporter.enqueueTrace({ trace_id: "a".repeat(32), status: "ok" }); // deduped to 1 trace
    for (let i = 0; i < 6; i++) {
      exporter.enqueueSpan({ trace_id: "a".repeat(32), span_id: `${i}`.padStart(16, "0") });
    }
    exporter.enqueueScore({ trace_id: "a".repeat(32), name: "ok", value: 1 });

    // 1 deduped trace + 6 spans + 1 score = 8 items -> ceil(8/3) = 3 batches
    const ok = await exporter.flush();
    expect(ok).toBe(true);
    expect(sent).toHaveLength(3);
    for (const batch of sent) {
      const total = batch.traces.length + batch.spans.length + (batch.scores?.length ?? 0);
      expect(total).toBeLessThanOrEqual(3);
    }
    await exporter.shutdown();
  });

  it("retries 429 honoring Retry-After header and succeeds", async () => {
    const sleeps: number[] = [];
    let attempts = 0;
    const mockFetch: typeof globalThis.fetch = async () => {
      attempts++;
      if (attempts === 1) {
        return new Response("rate limited", {
          status: 429,
          headers: { "Retry-After": "1.5" },
        });
      }
      if (attempts === 2) {
        return new Response("server error", { status: 503 });
      }
      return new Response(JSON.stringify({ accepted_traces: 0, accepted_spans: 1 }), {
        status: 200,
      });
    };

    const exporter = new BatchExporter({
      baseUrl: "http://collector.invalid",
      apiKey: "at_test",
      flushIntervalMs: 0,
      maxRetries: 3,
      fetch: mockFetch,
      sleep: async (ms) => {
        sleeps.push(ms);
      },
    });

    exporter.enqueueSpan({ trace_id: "a".repeat(32), span_id: "b".repeat(16) });
    await exporter.flush();

    expect(attempts).toBe(3);
    expect(sleeps[0]).toBe(1500); // honored Retry-After: 1.5s
    expect(sleeps).toHaveLength(2);
    await exporter.shutdown();
  });

  it("does not retry non-429 4xx responses and handles concurrent flush calls", async () => {
    let attempts = 0;
    const mockFetch: typeof globalThis.fetch = async () => {
      attempts++;
      return new Response("unauthorized", { status: 401 });
    };

    const exporter = new BatchExporter({
      baseUrl: "http://collector.invalid",
      apiKey: "at_bad",
      flushIntervalMs: 0,
      maxRetries: 3,
      fetch: mockFetch,
      sleep: async () => {},
    });

    exporter.enqueueSpan({ trace_id: "a".repeat(32), span_id: "b".repeat(16) });
    const [r1, r2] = await Promise.all([exporter.flush(), exporter.flush()]);
    expect(r1).toBe(true);
    expect(r2).toBe(true);
    expect(attempts).toBe(1);
    await exporter.shutdown();
  });
});
