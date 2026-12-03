import { describe, expect, it } from "vitest";

import { AgentTracer, type ExporterLike } from "../src/index.js";

class CapturingExporter implements ExporterLike {
  spans: Record<string, unknown>[] = [];
  traces: Record<string, unknown>[] = [];
  scores: Record<string, unknown>[] = [];

  enqueueSpan(p: Record<string, unknown>): void {
    this.spans.push(p);
  }
  enqueueTrace(p: Record<string, unknown>): void {
    this.traces.push(p);
  }
  enqueueScore(p: Record<string, unknown>): void {
    this.scores.push(p);
  }
  async flush(): Promise<boolean> {
    return true;
  }
  async shutdown(): Promise<void> {}
  completedSpans(): Record<string, unknown>[] {
    return this.spans.filter((s) => s.status !== "running");
  }
}

describe("OpenAI & Anthropic auto-instrumentation", () => {
  it("instruments OpenAI chat completions (non-streaming + streaming) and uninstruments cleanly", async () => {
    const exporter = new CapturingExporter();
    const tracer = new AgentTracer({ exporter });

    const fakeOpenAI = {
      chat: {
        completions: {
          async create(body: Record<string, unknown>) {
            if (body.stream) {
              return {
                async *[Symbol.asyncIterator]() {
                  yield {
                    model: "gpt-4.1",
                    choices: [{ delta: { content: "Hel" } }],
                  };
                  yield {
                    model: "gpt-4.1",
                    choices: [
                      {
                        delta: {
                          content: "lo",
                          tool_calls: [
                            {
                              index: 0,
                              id: "tc_1",
                              type: "function",
                              function: { name: "search", arguments: '{"q":"docs"}' },
                            },
                          ],
                        },
                      },
                    ],
                    usage: {
                      prompt_tokens: 100,
                      completion_tokens: 15,
                      prompt_tokens_details: { cached_tokens: 25 },
                    },
                  };
                },
              };
            }
            return {
              model: "gpt-4.1",
              choices: [
                {
                  message: {
                    role: "assistant",
                    content: "Hi",
                    tool_calls: [
                      { id: "c1", type: "function", function: { name: "lookup", arguments: "{}" } },
                    ],
                  },
                },
              ],
              usage: {
                prompt_tokens: 80,
                completion_tokens: 10,
                prompt_tokens_details: { cached_tokens: 30 },
              },
            };
          },
        },
      },
    };

    const h1 = tracer.instrumentOpenAI(fakeOpenAI);
    const h2 = tracer.instrumentOpenAI(fakeOpenAI);
    expect(h1).toBe(h2);

    await fakeOpenAI.chat.completions.create({
      model: "gpt-4.1",
      messages: [{ role: "user", content: "hi" }],
    });
    const nonStream = exporter.completedSpans().at(-1)!;
    expect(nonStream.kind).toBe("LLM");
    expect(nonStream.input_tokens).toBe(50); // 80 - 30 cached
    expect(nonStream.cache_read_tokens).toBe(30);
    expect(nonStream.output_tokens).toBe(10);
    expect((nonStream.output as { tool_calls: unknown[] }).tool_calls).toHaveLength(1);

    const stream = (await fakeOpenAI.chat.completions.create({
      model: "gpt-4.1",
      messages: [{ role: "user", content: "stream" }],
      stream: true,
    })) as AsyncIterable<unknown>;
    const chunks: unknown[] = [];
    for await (const c of stream) chunks.push(c);
    expect(chunks).toHaveLength(2);

    const streamSpan = exporter.completedSpans().at(-1)!;
    expect(typeof streamSpan.ttft_ms).toBe("number");
    expect((streamSpan.output as { content: string }).content).toBe("Hello");
    expect(streamSpan.input_tokens).toBe(75); // 100 - 25 cached
    expect(streamSpan.cache_read_tokens).toBe(25);

    const before = exporter.completedSpans().length;
    h1.uninstrument();
    await fakeOpenAI.chat.completions.create({ model: "gpt-4.1", messages: [] });
    expect(exporter.completedSpans().length).toBe(before);
  });

  it("instruments Anthropic messages.create and messages.stream with cache tokens & tool_use", async () => {
    const exporter = new CapturingExporter();
    const tracer = new AgentTracer({ exporter });

    const fakeAnthropic = {
      messages: {
        async create(_body: Record<string, unknown>) {
          return {
            model: "claude-sonnet-5",
            role: "assistant",
            content: [
              { type: "text", text: "Checking weather." },
              { type: "tool_use", id: "tu_1", name: "weather", input: { city: "NYC" } },
            ],
            usage: {
              input_tokens: 60,
              output_tokens: 20,
              cache_read_input_tokens: 200,
              cache_creation_input_tokens: 40,
            },
          };
        },
        stream(_body: Record<string, unknown>) {
          return {
            async *[Symbol.asyncIterator]() {
              yield {
                type: "message_start",
                message: {
                  model: "claude-sonnet-5",
                  usage: {
                    input_tokens: 30,
                    cache_read_input_tokens: 100,
                    cache_creation_input_tokens: 10,
                  },
                },
              };
              yield { type: "content_block_delta", delta: { type: "text_delta", text: "Sunny " } };
              yield { type: "content_block_delta", delta: { type: "text_delta", text: "72F" } };
              yield { type: "message_delta", usage: { output_tokens: 8 } };
            },
          };
        },
      },
    };

    const handle = tracer.instrumentAnthropic(fakeAnthropic);
    expect(tracer.instrumentAnthropic(fakeAnthropic)).toBe(handle);

    await fakeAnthropic.messages.create({
      model: "claude-sonnet-5",
      system: "Be concise",
      messages: [{ role: "user", content: "NYC weather?" }],
    });
    const span = exporter.completedSpans().at(-1)!;
    expect(span.input).toEqual({
      messages: [{ role: "user", content: "NYC weather?" }],
      system: "Be concise",
    });
    expect(span.input_tokens).toBe(60);
    expect(span.output_tokens).toBe(20);
    expect(span.cache_read_tokens).toBe(200);
    expect(span.cache_creation_tokens).toBe(40);
    expect((span.output as { tool_calls: Array<{ name: string }> }).tool_calls[0]?.name).toBe(
      "weather",
    );

    const stream = fakeAnthropic.messages.stream({
      model: "claude-sonnet-5",
      messages: [{ role: "user", content: "Stream" }],
    }) as AsyncIterable<unknown>;
    for await (const _e of stream) {
      // consume
    }
    const streamSpan = exporter.completedSpans().at(-1)!;
    expect(typeof streamSpan.ttft_ms).toBe("number");
    expect(streamSpan.output).toEqual({ role: "assistant", content: "Sunny 72F" });
    expect(streamSpan.input_tokens).toBe(30);
    expect(streamSpan.output_tokens).toBe(8);
    expect(streamSpan.cache_read_tokens).toBe(100);
    expect(streamSpan.cache_creation_tokens).toBe(10);

    const before = exporter.completedSpans().length;
    handle.uninstrument();
    await fakeAnthropic.messages.create({ model: "claude-sonnet-5", messages: [] });
    expect(exporter.completedSpans().length).toBe(before);
  });
});
