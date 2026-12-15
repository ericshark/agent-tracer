import { describe, expect, it } from "vitest";

import {
  AgentTracer,
  REDACTED,
  currentSpan,
  currentTrace,
  defaultRedactor,
  newSpanId,
  newTraceId,
  safeJson,
  type ExporterLike,
} from "../src/index.js";

class CapturingExporter implements ExporterLike {
  spans: Record<string, unknown>[] = [];
  traces: Record<string, unknown>[] = [];
  scores: Record<string, unknown>[] = [];

  enqueueSpan(payload: Record<string, unknown>): void {
    this.spans.push(payload);
  }
  enqueueTrace(payload: Record<string, unknown>): void {
    this.traces.push(payload);
  }
  enqueueScore(payload: Record<string, unknown>): void {
    this.scores.push(payload);
  }
  async flush(): Promise<boolean> {
    return true;
  }
  async shutdown(): Promise<void> {}
  completedSpans(): Record<string, unknown>[] {
    return this.spans.filter((s) => s.status !== "running");
  }
}

describe("IDs & context propagation", () => {
  it("generates valid W3C hex trace and span IDs", () => {
    const tid = newTraceId();
    const sid = newSpanId();
    expect(tid).toMatch(/^[0-9a-f]{32}$/);
    expect(sid).toMatch(/^[0-9a-f]{16}$/);
  });

  it("isolates concurrent async traces via AsyncLocalStorage and nests spans", async () => {
    const exporter = new CapturingExporter();
    const tracer = new AgentTracer({ exporter, environment: "staging", release: "1.0.0" });

    await Promise.all(
      ["run-a", "run-b"].map((runName) =>
        tracer.trace(runName, { sessionId: `sess-${runName}` }, async (trace) => {
          expect(currentTrace()?.traceId).toBe(trace.traceId);
          await tracer.agent("router", async (agentSpan) => {
            expect(currentSpan()?.spanId).toBe(agentSpan.spanId);
            await new Promise((r) => setTimeout(r, runName === "run-a" ? 15 : 5));
            await tracer.llm("claude-sonnet-5", { messages: [{ role: "user", content: runName }] }, async (llm) => {
              llm.markFirstToken();
              llm.setOutput("ok").setUsage({ inputTokens: 12, outputTokens: 4, cacheReadTokens: 50 });
              llm.score("quality", 0.95);
            });
            await tracer.tool("search", { input: { q: runName } }, (t) => {
              t.setOutput([runName]);
            });
          });
          trace.score("resolved", true);
        }),
      ),
    );

    const completed = exporter.completedSpans();
    expect(completed).toHaveLength(6);
    const traceIds = new Set(completed.map((s) => s.trace_id));
    expect(traceIds.size).toBe(2);

    // Every child span must point to its own trace's router span
    const routersByTrace = new Map(
      completed.filter((s) => s.kind === "AGENT").map((s) => [s.trace_id, s.span_id]),
    );
    for (const s of completed.filter((s) => s.kind !== "AGENT")) {
      expect(s.parent_span_id).toBe(routersByTrace.get(s.trace_id));
    }
    expect(exporter.scores).toHaveLength(4);
    expect(exporter.traces.at(-1)?.environment).toBe("staging");
    expect(exporter.traces.at(-1)?.release).toBe("1.0.0");
  });

  it("supports observe() for sync, async, and async generator functions", async () => {
    const exporter = new CapturingExporter();
    const tracer = new AgentTracer({ exporter });

    const syncFn = tracer.observe((x: number) => x + 1, { name: "inc", kind: "TOOL" });
    expect(syncFn(41)).toBe(42);

    const asyncFn = tracer.observe(
      async (q: string) => {
        await Promise.resolve();
        return `result:${q}`;
      },
      { name: "fetchDocs", kind: "RETRIEVER" },
    );
    expect(await asyncFn("refund")).toBe("result:refund");

    const streamFn = tracer.observe(
      async function* (word: string) {
        yield "hello ";
        yield word;
      },
      { name: "streamReply", kind: "LLM" },
    );
    const parts: string[] = [];
    for await (const chunk of streamFn("ts")) {
      parts.push(chunk);
    }
    expect(parts.join("")).toBe("hello ts");

    const [incSpan, retSpan, streamSpan] = exporter.completedSpans();
    expect(incSpan?.kind).toBe("TOOL");
    expect(incSpan?.output).toBe(42);
    expect(retSpan?.kind).toBe("RETRIEVER");
    expect(retSpan?.output).toBe("result:refund");
    expect(streamSpan?.kind).toBe("LLM");
    expect(streamSpan?.output).toBe("hello ts");
    expect(typeof streamSpan?.ttft_ms).toBe("number");
  });
});

describe("Redaction & safeJson", () => {
  it("scrubs secrets and PII recursively while ignoring non-Luhn numbers", () => {
    const data = {
      auth: "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
      openai: "sk-proj-abcdefghijklmnop1234",
      anthropic: "sk-ant-api03-secretvalue1234",
      tracer: "at_live_1234567890",
      aws: "AKIAIOSFODNN7EXAMPLE",
      nested: [
        { email: "user@example.com", ssn: "123-45-6789" },
        { card: "4111-1111-1111-1111", order: "1234567890123456" },
      ],
    };
    const out = defaultRedactor(data) as typeof data;
    expect(out.auth).toBe(`Bearer ${REDACTED}`);
    expect(out.openai).toBe(REDACTED);
    expect(out.anthropic).toBe(REDACTED);
    expect(out.tracer).toBe(REDACTED);
    expect(out.aws).toBe(REDACTED);
    expect(out.nested[0]?.email).toBe(REDACTED);
    expect(out.nested[0]?.ssn).toBe(REDACTED);
    expect(out.nested[1]?.card).toBe(REDACTED);
    expect(out.nested[1]?.order).toBe("1234567890123456");
  });

  it("applies redact: true and truncates oversized values", () => {
    const exporter = new CapturingExporter();
    const tracer = new AgentTracer({ exporter, redact: true });

    tracer.span("check", { input: { email: "ada@example.com" } }, (s) => {
      s.setOutput("x".repeat(80_000));
    });

    const span = exporter.completedSpans()[0]!;
    expect(span.input).toEqual({ email: REDACTED });
    expect((span.output as { _truncated: boolean })._truncated).toBe(true);

    // Circular objects do not crash safeJson
    const cyclic: Record<string, unknown> = { ok: true };
    cyclic.self = cyclic;
    expect(safeJson(cyclic)).toEqual({ ok: true, self: "[Circular]" });
  });
});

describe("Datasets & Experiments", () => {
  it("creates datasets, paginates get(), and runs experiments with local & server evaluators", async () => {
    const calls: Array<{ method: string; url: string; body: unknown }> = [];
    const mockFetch: typeof globalThis.fetch = async (input, init) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      const body = init?.body ? JSON.parse(String(init.body)) : null;
      calls.push({ method: init?.method ?? "GET", url, body });

      if (url.endsWith("/v1/datasets") && init?.method === "POST") {
        return new Response(JSON.stringify({ id: "ds-1", name: "capitals", description: null }), {
          status: 201,
        });
      }
      if (url.includes("/v1/datasets/capitals/items")) {
        return new Response(JSON.stringify([{ id: "i1" }, { id: "i2" }]), { status: 201 });
      }
      if (url.includes("/v1/datasets/capitals?")) {
        return new Response(
          JSON.stringify({
            id: "ds-1",
            name: "capitals",
            item_count: 2,
            items: [
              { id: "i1", input: "paris", expected_output: "PARIS" },
              { id: "i2", input: "bad", expected_output: "BAD" },
            ],
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/v1/experiments")) {
        return new Response(JSON.stringify({ id: "exp-1", status: "running" }), { status: 201 });
      }
      if (url.endsWith("/v1/experiments/exp-1/items")) {
        return new Response(JSON.stringify({ accepted: 2 }), { status: 201 });
      }
      if (url.endsWith("/v1/experiments/exp-1/complete")) {
        return new Response(
          JSON.stringify({
            id: "exp-1",
            status: "completed",
            summary: { scores: { exact: { mean: 1.0 }, judge: { mean: 0.9 } } },
          }),
          { status: 200 },
        );
      }
      return new Response("not found", { status: 404 });
    };

    const exporter = new CapturingExporter();
    const tracer = new AgentTracer({
      apiKey: "at_test",
      baseUrl: "http://collector.invalid",
      uiBaseUrl: "https://ui.example.com",
      exporter,
      fetch: mockFetch,
    });

    const ds = await tracer.datasets.create("capitals");
    expect(ds.name).toBe("capitals");
    const added = await tracer.datasets.addItems("capitals", [
      { input: "paris", expectedOutput: "PARIS" },
    ]);
    expect(added).toBe(2);

    const result = await tracer.experiment("ts-run", {
      dataset: "capitals",
      task: async (inp) => {
        if (inp === "bad") throw new Error("boom");
        return String(inp).toUpperCase();
      },
      evaluators: [
        {
          name: "exact",
          config: { strict: true },
          fn: ({ output, expected }) => output === expected,
        },
      ],
      serverEvaluators: ["judge"],
      concurrency: 2,
    });

    expect(result.status).toBe("completed");
    expect(result.url).toBe("https://ui.example.com/experiments/exp-1");
    expect(result.errorCount).toBe(1);
    expect(result.scores).toEqual({ exact: 1.0, judge: 0.9 });

    expect(calls.find((c) => c.url.endsWith("/v1/experiments"))?.body).toMatchObject({
      local_evaluators: [{ name: "exact", config: { strict: true } }],
    });
    const uploaded = calls.find((c) => c.url.endsWith("/v1/experiments/exp-1/items"))?.body as {
      items: Array<{ error: string | null; scores: Array<{ name: string; value: unknown }> }>;
    };
    expect(uploaded.items[0]?.scores).toEqual([{ name: "exact", value: true }]);
    expect(uploaded.items[1]?.error).toBe("Error: boom");
  });

  it("attaches git info, test results, and span prompt revision metadata", () => {
    const traces: Record<string, unknown>[] = [];
    const spans: Record<string, unknown>[] = [];
    const tracer = new AgentTracer({
      exporter: {
        enqueueTrace: (t) => traces.push(t),
        enqueueSpan: (s) => spans.push(s),
        enqueueScore: () => {},
        flush: async () => true,
        shutdown: async () => {},
      },
    });

    tracer.trace("duel-ts", (trace) => {
      trace
        .setGitInfo({ branch: "worktree/ts-fix", commitSha: "abcdef1", filesChanged: 2 })
        .setTestResults({ status: "passed", passed: 5, failed: 0, coveragePct: 88.2 });
      tracer.llm(
        "claude-sonnet-5",
        { messages: [{ role: "user", content: "hi" }], promptName: "agent-prompt", promptRevision: "rev-9" },
        (span) => {
          span.setOutput("done");
        },
      );
    });

    const finalTrace = traces[traces.length - 1]!;
    expect(finalTrace.git).toMatchObject({
      branch: "worktree/ts-fix",
      commit_sha: "abcdef1",
      files_changed: 2,
    });
    expect(finalTrace.test_results).toMatchObject({
      status: "passed",
      passed: 5,
      failed: 0,
      coverage_pct: 88.2,
    });
    const completedSpan = spans.find((s) => s.status === "ok")!;
    expect(completedSpan.attributes).toMatchObject({
      "prompt.name": "agent-prompt",
      "prompt.revision": "rev-9",
    });
  });
});
