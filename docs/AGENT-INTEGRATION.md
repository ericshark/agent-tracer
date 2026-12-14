# Agent Tracer Integration Guide (for Coding Agents)

[OpenTelemetry quickstart for LangChain and OpenAI](otlp-quickstart.md)

Use this guide to instrument an AI application so its LLM calls, tool calls, agent steps, token usage, costs, and errors stream to the hosted Agent Tracer deployment.

## Hosted endpoints

- **Dashboard UI:** `https://agent-tracer.ericzwierzynski.dev`
- **Ingest & API base URL (`AGENT_TRACER_BASE_URL`):** `https://agent-tracer-api.onrender.com`
  - Always use the Render API URL for SDKs and OTLP (`https://agent-tracer-api.onrender.com`). The Vercel dashboard domain proxies `/api/*` only, not `/v1/*`.
  - Render Free sleeps after ~15 minutes of inactivity; the first request after idle may take 30–60 seconds to wake up.

## Environment variables

Configure these in the target project's local `.env` (gitignored) and production host secrets, and document placeholders in `.env.example`:

| Variable | Value | Required |
| --- | --- | --- |
| `AGENT_TRACER_API_KEY` | Project ingest key (`at_...`) from Dashboard → *Settings → API keys* | Yes (when unset, SDKs safely no-op) |
| `AGENT_TRACER_BASE_URL` | `https://agent-tracer-api.onrender.com` | Yes (SDK default is `http://localhost:8000`) |
| `AGENT_TRACER_ENVIRONMENT` | e.g. `development`, `staging`, `production` | Optional (stamps every trace) |
| `AGENT_TRACER_RELEASE` | e.g. git SHA or semver | Optional (stamps every trace) |

Rules:
- Keep `AGENT_TRACER_API_KEY` server-side only (never expose it in browser bundles or `VITE_`/`NEXT_PUBLIC_` variables, and never commit real keys).
- Prefer an ingest-only key (`scopes: ["ingest"]`) for runtime services. Use a full-scope key only when calling datasets/experiments APIs.

---

## Integration steps

Follow these steps in order. Do not skip verification.

### 1. Inspect the target codebase
Identify:
- Language/runtime (Python, TypeScript/JavaScript, or other) and deployment target (long-lived server, CLI/script, or serverless/edge).
- Every AI call site: OpenAI, Anthropic, Google GenAI (`google-genai`), LangChain/LangGraph, MCP tools, Vercel AI SDK, or custom HTTP LLM/tool wrappers.
- Top-level request/run entrypoints (chat turn, agent run, background job) and whether user/session IDs exist.
- Whether prompts/outputs can contain PII or secrets (if so, enable `redact=True` / `redact: true`).

**Done when:** you have a concrete list of entrypoints and AI call sites to instrument.

### 2. Install the integration for the project's stack

Pick the branch that matches the target repo. Neither SDK is published to PyPI or npm yet, so install directly from Git/local or use standard OTLP.

#### Branch A — Python (`agent-tracer-sdk`)
Install from GitHub (works locally, in CI, Docker, Heroku, Render):
```bash
pip install "agent-tracer-sdk @ git+https://github.com/ericshark/agent-tracer.git#subdirectory=sdk"
# or with uv:
uv add "agent-tracer-sdk @ git+https://github.com/ericshark/agent-tracer.git#subdirectory=sdk"
```
(For strictly local-only work on this machine, `pip install -e /home/eric/GitHub/dev-tools/agent-tracer/sdk` also works; use the GitHub URL in `pyproject.toml`/`requirements.txt` for any deployed repo.)

#### Branch B — TypeScript / JavaScript (`@agent-tracer/sdk` or OTLP)
Because `sdk-ts/` is a monorepo subdirectory not yet published to npm:
- **Local-only project on this machine:** build once if needed (`cd /home/eric/GitHub/dev-tools/agent-tracer/sdk-ts && npm run build`) and install via `npm install file:/home/eric/GitHub/dev-tools/agent-tracer/sdk-ts`.
- **Deployed Node/Next.js/Vercel/Render project:** use **Branch C (OpenTelemetry OTLP/HTTP)** (works cleanly with Vercel AI SDK `experimental_telemetry: { isEnabled: true }` and standard OTel packages from npm) OR vendor `sdk-ts/src/` into a small internal helper module (it has zero runtime dependencies).

#### Branch C — OpenTelemetry / OTLP (any language, or deployed Node/Vercel AI SDK)
Agent Tracer natively ingests OTLP/HTTP (`application/x-protobuf` and `application/json`, with optional gzip) at `https://agent-tracer-api.onrender.com/v1/traces`, mapping both OpenInference and OTel GenAI (`gen_ai.*`) semantic conventions.

Configure standard OTLP environment variables:
```dotenv
OTEL_EXPORTER_OTLP_ENDPOINT=https://agent-tracer-api.onrender.com
OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer at_your_key_here"
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
OTEL_EXPORTER_OTLP_COMPRESSION=gzip
```
In Node/Next.js, configure `OTLPTraceExporter` (`@opentelemetry/exporter-trace-otlp-http` or `-proto`) with `url: "${AGENT_TRACER_BASE_URL}/v1/traces"` and `headers: { Authorization: "Bearer " + process.env.AGENT_TRACER_API_KEY }`.

**Done when:** dependencies install cleanly and typecheck/import succeeds.

### 3. Initialize a single shared tracer module

Create one dedicated module (e.g. `tracing.py` or `lib/tracing.ts`) so initialization, auto-instrumentation, redaction, and shutdown live in one place.

#### Python singleton pattern
```python
import atexit
from agent_tracer import AgentTracer

tracer = AgentTracer(redact=True)  # reads AGENT_TRACER_API_KEY, AGENT_TRACER_BASE_URL, AGENT_TRACER_ENVIRONMENT, AGENT_TRACER_RELEASE
atexit.register(tracer.shutdown)

def init_tracing() -> AgentTracer:
    """Call once at app startup to patch installed LLM SDKs."""
    # Enable only the providers this project actually uses:
    # tracer.instrument_openai()
    # tracer.instrument_anthropic()
    # tracer.instrument_google_genai()
    return tracer
```
- All three `instrument_*` methods accept an optional `client=` argument to patch a single client instance instead of global classes, and support both sync and async + streaming (including TTFT and cached/reasoning tokens).
- For FastAPI / Starlette / ASGI servers, call `init_tracing()` in lifespan startup and `tracer.shutdown()` on shutdown.

#### TypeScript singleton pattern (when using `@agent-tracer/sdk`)
```ts
import { AgentTracer } from "@agent-tracer/sdk";

export const tracer = new AgentTracer({
  apiKey: process.env.AGENT_TRACER_API_KEY,
  baseUrl: process.env.AGENT_TRACER_BASE_URL,
  environment: process.env.AGENT_TRACER_ENVIRONMENT,
  release: process.env.AGENT_TRACER_RELEASE,
  redact: true,
});
// Patch client instances once after creating them:
// tracer.instrumentOpenAI(openaiClient);
// tracer.instrumentAnthropic(anthropicClient);
```

**Done when:** a single shared tracer module exists, starts cleanly with `AGENT_TRACER_API_KEY` unset (no-op mode), and flushes on process shutdown.

### 4. Wrap top-level runs, tools, and custom spans

Auto-instrumentors capture individual LLM calls, but wrapping the outer execution groups them into one trace tree with session/user analytics.

- **Python top-level trace + tools/agents:**
  ```python
  with tracer.trace(
      "chat-turn",
      session_id=conversation_id,   # enables Sessions view
      user_id=user_id,              # enables Users analytics
      tags=["chat"],
      metadata={"route": "/api/chat"},
  ):
      reply = run_agent(prompt)     # auto-instrumented LLM calls attach as child spans
  ```
  - Decorate tool or helper functions (sync, async, or streaming generators) with `@tracer.observe(kind="TOOL")` or `@tracer.observe(kind="AGENT")`.
  - For LangChain / LangGraph, pass `callbacks=[AgentTracerCallbackHandler(tracer)]` (or `config={"callbacks": [handler]}`).
  - For MCP tools, wrap handlers with `instrument_mcp_tool(tracer, fn)`.
  - For unsupported LLM providers or manual spans, use `with tracer.llm(model=..., messages=...) as span:` and call `span.set_output(...)` and `span.set_usage(input_tokens=..., output_tokens=...)`.

- **TypeScript top-level trace + tools/agents:**
  ```ts
  const result = await tracer.trace(
    "chat-turn",
    { sessionId: conversationId, userId, tags: ["chat"] },
    async () => {
      return await tracer.agent("assistant", async () => {
        // instrumentOpenAI / instrumentAnthropic calls attach automatically via AsyncLocalStorage
        return await runAgent(prompt);
      });
    },
  );
  ```
  - Wrap custom tools with `await tracer.tool("search_docs", { input }, async (span) => { ...; span.setOutput(res); return res; })`.

- **Short-lived scripts & serverless (Vercel Functions / AWS Lambda):**
  - Background batching will be cut off if the process or function exits before flushing. Call `tracer.flush()` (Python) or `await tracer.flush()` (TypeScript, or pass it to Next.js `after()` / Vercel `waitUntil()`) before returning.

**Done when:** every top-level AI workflow opens a trace (with `session_id` and `user_id` when available), all LLM calls and tool calls emit spans under that trace, and serverless/CLI exit paths flush pending batches.

### 5. Document env vars and verify end-to-end

1. Add `AGENT_TRACER_API_KEY=` and `AGENT_TRACER_BASE_URL=https://agent-tracer-api.onrender.com` placeholders to the target project's `.env.example` (never commit real keys).
2. Run the target project's existing test suite / typecheck / lint with `AGENT_TRACER_API_KEY` **unset** to confirm tracing degrades cleanly to no-op and breaks nothing.
3. If `AGENT_TRACER_API_KEY` is present in the environment, run one real (or smoke) traced execution and confirm:
   - `tracer.flush()` succeeds without `401` or network errors (remember Render Free may take up to 60s to wake if idle; wake it first with `curl -sf --max-time 65 https://agent-tracer-api.onrender.com/readyz`).
   - Do not print or log the API key.
4. Confirm zero temporary test scripts or stray processes remain.

**Done when:** all existing checks pass with tracing disabled, `.env.example` is updated, and (if a key is configured) a live trace is sent cleanly to `https://agent-tracer-api.onrender.com`.

---

## Troubleshooting

| Symptom | Cause & Fix |
| --- | --- |
| `401` on ingest | Wrong, revoked, or missing `AGENT_TRACER_API_KEY`. Create a fresh key in Dashboard → *Settings → API keys*. |
| `404` or HTML returned on `/v1/ingest` | `AGENT_TRACER_BASE_URL` points to `agent-tracer.ericzwierzynski.dev` instead of `https://agent-tracer-api.onrender.com`. |
| First trace times out or delays | Render Free was asleep. Wait ~30–60s or ping `/readyz`; subsequent batches are fast. |
| Traces missing from CLI or Vercel Function | Process exited before the background exporter flushed. Call `tracer.flush()` / `await tracer.flush()` before exit. |
| Spans appear as separate traces instead of nested | Wrap the outer workflow in `tracer.trace(...)` so child spans share the active context. |
