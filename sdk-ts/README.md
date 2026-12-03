# `@agent-tracer/sdk`

Zero-dependency TypeScript / JavaScript SDK for [Agent Tracer](../README.md).
Works in Node.js 18+, Edge runtimes, and browsers with dual ESM + CommonJS exports.

## Quick start

```ts
import { AgentTracer } from "@agent-tracer/sdk";

const tracer = new AgentTracer({
  apiKey: process.env.AGENT_TRACER_API_KEY,
  baseUrl: process.env.AGENT_TRACER_BASE_URL ?? "http://localhost:8000",
  redact: true, // optional built-in PII & secret scrubbing
});

await tracer.trace("support-run", { sessionId: "user-42" }, async () => {
  await tracer.agent("router", async () => {
    await tracer.llm("claude-sonnet-5", { messages }, async (llm) => {
      const reply = await callModel(messages);
      llm.setOutput(reply).setUsage({ inputTokens: 812, outputTokens: 310 });
      return reply;
    });
  });
});

await tracer.shutdown();
```

## Auto-instrumentation

```ts
import OpenAI from "openai";
import Anthropic from "@anthropic-ai/sdk";

const openai = new OpenAI();
const anthropic = new Anthropic();

const h1 = tracer.instrumentOpenAI(openai);
const h2 = tracer.instrumentAnthropic(anthropic);

// Later, to restore original methods:
h1.uninstrument();
h2.uninstrument();
```

## Datasets & Experiments

```ts
await tracer.datasets.create("billing-questions");
await tracer.datasets.addItems("billing-questions", [
  { input: { question: "Refund window?" }, expectedOutput: "30 days" },
]);

const result = await tracer.experiment("prompt-v2", {
  dataset: "billing-questions",
  task: async (input) => myAgent(input),
  evaluators: [
    {
      name: "contains_30",
      fn: ({ output }) => String(output).includes("30"),
    },
  ],
  serverEvaluators: ["correctness"],
});

console.log(result.scores);
```
