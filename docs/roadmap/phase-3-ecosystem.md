# Phase 3 — Developer Experience & Ecosystem Integrations

**Prerequisite:** Phase 2 completed (`[x]` in [README.md](README.md))  
**DB Migrations:** None  
**Follow protocol in:** [README.md](README.md)

## Goal

Make Agent Tracer effortless to adopt across Python and TypeScript AI stacks: client-side PII redaction, streaming `@observe`, one-line LLM/framework auto-instrumentation, full OTLP/HTTP Protobuf + OpenTelemetry GenAI semantic conventions, a CI/CD evaluation gate CLI & GitHub Action, and a zero-dependency TypeScript SDK (`sdk-ts/`).

---

## Checklist

### 3.1 Python SDK — PII Redaction, Generator Streaming & Auto-Instrumentation

- [x] **Client-side PII & secret redaction** (`sdk/src/agent_tracer/redact.py` [NEW], `sdk/src/agent_tracer/serialize.py`, `sdk/src/agent_tracer/client.py`):
  - Implement `default_redactor(value)` scrubbing Bearer tokens, API keys (`sk-...`, `sk-ant-...`, `at_...`, AWS `AKIA...`), emails, SSNs, and credit card numbers recursively across dicts/lists/strings.
  - Add `redact: Callable[[Any], Any] | bool | None = None` parameter to `AgentTracer(...)` (`True` enables `default_redactor`; a callable runs custom redaction before payloads leave the host process).
  - Optimize `safe_json` to avoid unnecessary `json.loads(json.dumps(...))` round-trips when values are already JSON-primitive and under `MAX_VALUE_BYTES`.
- [x] **Streaming generator support in `@tracer.observe`** (`sdk/src/agent_tracer/client.py`):
  - Detect sync generators (`inspect.isgeneratorfunction`) and async generators (`inspect.isasyncgenfunction`).
  - Keep the span open across yields, call `span.mark_first_token()` automatically on the first yielded chunk, accumulate string/preview output cleanly (bounded), record exceptions, and close the span in `finally:`.
- [x] **One-line auto-instrumentors (lazy imports — keep `httpx` as the only hard dependency)** (`sdk/src/agent_tracer/instrument/` [NEW]):
  - `instrument/__init__.py` exporting public helpers and methods on `AgentTracer`:
    - `tracer.instrument_openai(client=None)` (`instrument/openai.py`): wraps `chat.completions.create` (and `responses.create` if present) for sync, async, and streaming calls — captures model, messages, `tool_calls`, TTFT, uncached `input_tokens`, `output_tokens`, `cache_read_tokens`.
    - `tracer.instrument_anthropic(client=None)` (`instrument/anthropic.py`): wraps `messages.create` and `messages.stream` for sync & async — captures system prompt, messages, text + `tool_use` blocks, TTFT, `cache_read_input_tokens`, `cache_creation_input_tokens`.
    - `tracer.instrument_google_genai(client=None)` (`instrument/google_genai.py`): wraps `models.generate_content` / `generate_content_stream` (sync & async).
    - `instrument/callbacks.py`: lightweight `AgentTracerCallbackHandler` compatible with LangChain/LangGraph callbacks plus an `instrument_mcp_tool` decorator helper.
  - Ensure every instrumentor is idempotent (calling twice does not double-wrap) and supports `uninstrument()`.

### 3.2 Full OTLP/HTTP Protobuf & OpenTelemetry GenAI Semantic Conventions

- [x] **Add OTLP Protobuf decoding & gzip support** (`server/pyproject.toml`, `server/requirements.lock`, `server/app/api/ingest.py`, `server/app/core/otlp.py`):
  - Add `opentelemetry-proto` and `protobuf` to `server/pyproject.toml` and regenerate `server/requirements.lock` via `uv pip compile --python-version 3.12 --generate-hashes --no-build`.
  - In `POST /v1/traces`, support `Content-Encoding: gzip` (enforcing decompressed size <= `max_ingest_body_bytes` to prevent zip bombs!) and `Content-Type: application/x-protobuf` (decoding `ExportTraceServiceRequest` via `MessageToDict`, returning protobuf-encoded `ExportTraceServiceResponse` when requested, or JSON otherwise).
- [x] **Upgrade OTLP attribute mapping & validation** (`server/app/core/otlp.py`):
  - Strictly validate hex format (`^[0-9a-f]{32}$` / `^[0-9a-f]{16}$`) for `trace_id`, `span_id`, and `parent_span_id` so malformed OTLP spans are logged and skipped instead of raising a 500 `ValidationError`.
  - Map standard OTel GenAI conventions: `gen_ai.operation.name` (`chat`/`text_completion` → `LLM`, `execute_tool` → `TOOL`, `embeddings` → `EMBEDDING`, `invoke_agent` → `AGENT`), `gen_ai.usage.cache_read_input_tokens`, `gen_ai.usage.cache_creation_input_tokens`, `llm.token_count.prompt_details.cache_read`, and `gen_ai.system`.
  - Extract `resource.attributes` (`service.name`, `service.version`, `deployment.environment` / `deployment.environment.name`) into synthesized `TraceIn` entries (`release`, `environment`, `metadata`) passed alongside spans into `ingest_batch`.

### 3.3 CI/CD Evaluation Gate CLI & GitHub Action

- [x] **Add SDK-authenticated experiment comparison endpoint** (`server/app/api/experiments.py`):
  - Add `GET /v1/experiments/compare?ids=...` authenticated via `get_read_project`, sharing the same `compare_experiments` logic and project-isolation checks as `/api/experiments/compare`.
- [x] **Build `agent-tracer eval` CLI** (`sdk/src/agent_tracer/cli.py` [NEW], `sdk/pyproject.toml`):
  - Register `[project.scripts]` entrypoint `agent-tracer = "agent_tracer.cli:main"`.
  - Implement `agent-tracer eval`:
    - Args: `--module pkg.mod:fn`, `--dataset NAME`, `--name RUN`, `--evaluators ...` (local or `--server-evaluators ...`), `--baseline EXP_ID`, `--min-score name=0.8` (repeatable), `--fail-on-regression`, `--markdown-out PATH`, `--concurrency N`.
    - Runs `tracer.experiment(...)`, optionally fetches `/v1/experiments/compare` against `--baseline`, prints and optionally writes a GitHub-flavored Markdown summary table (score mean, delta, improved/regressed counts, 95% bootstrap CI), and exits `1` on statistically significant regression (`ci_high < 0`) or failed `--min-score` threshold.
- [x] **Create reusable GitHub Action** (`.github/actions/eval-gate/action.yml` [NEW]):
  - Composite action installing `sdk`, running `agent-tracer eval --markdown-out`, and writing the report to `$GITHUB_STEP_SUMMARY` (plus optional PR comment via `gh` when `GITHUB_TOKEN` is provided).

### 3.4 TypeScript / JavaScript SDK (`sdk-ts/`)

- [x] **Scaffold zero-dependency `@agent-tracer/sdk` package** (`sdk-ts/` [NEW]):
  - `sdk-ts/package.json` (`@agent-tracer/sdk`, dual ESM + CJS output, zero runtime dependencies, `typescript` + `vitest` devDependencies), `sdk-ts/tsconfig.json`, `sdk-ts/README.md`.
  - Core modules in `sdk-ts/src/`:
    - `ids.ts`: W3C 32-char trace IDs & 16-char span IDs via Web Crypto `crypto.getRandomValues`.
    - `context.ts`: `AsyncLocalStorage` context propagation in Node (loaded dynamically so browser/Edge runtimes fall back cleanly).
    - `redact.ts` & `serialize.ts`: `safeJson` truncation + built-in/custom redaction matching Python SDK.
    - `exporter.ts`: `BatchExporter` with `maxBatchSize` chunking, `429`/5xx retries honoring `Retry-After`, bounded queue, non-deadlocking `flush()`, `shutdown()`.
    - `client.ts`: `AgentTracer` with `trace()`, `span()`, `agent()`, `llm()`, `tool()`, `chain()`, `retriever()`, `observe()`, `score()`, `datasets` client, `experiment()`, `flush()`, `shutdown()`.
    - `instrument.ts`: lightweight `instrumentOpenAI(client)` and `instrumentAnthropic(client)` wrappers.
    - `index.ts`: clean public exports.
  - Unit tests in `sdk-ts/test/` covering context propagation, batch chunking, `429` retry, redaction, datasets, experiments, and mocked OpenAI/Anthropic instrumentation.
- [x] **Wire `sdk-ts` into CI & update docs** (`.github/workflows/ci.yml`, `docs/reference.md`, `web/src/pages/Settings.tsx`):
  - Add `sdk-ts` job (`npm ci`, `npm test`, `npm run build`) to `.github/workflows/ci.yml`.
  - Document auto-instrumentation, PII redaction, OTLP Protobuf, `agent-tracer eval`, and `@agent-tracer/sdk` in `docs/reference.md` and `Settings.tsx` quickstart tabs (Python / TypeScript / OTel).

---

## Phase 3 Completion Criteria

- Every checkbox above is `[x]`.
- New tests passing:
  - `sdk/tests/test_redact.py`, `sdk/tests/test_instrument.py` (mocked OpenAI/Anthropic/Gemini sync/async/streaming + TTFT + LangChain callback), `sdk/tests/test_cli.py`, generator streaming tests in `sdk/tests/test_sdk.py`.
  - `server/tests/test_otlp.py` expanded for Protobuf, gzip, zip-bomb size cap, `gen_ai.*` attributes, `resource.attributes`, and malformed hex IDs.
  - `server/tests/test_experiments.py` covering `GET /v1/experiments/compare`.
  - `cd sdk-ts && npm test && npm run build` passes cleanly.
- All standard verification gates in [README.md](README.md) pass (`pytest` server + SDK, `ruff`, `pip check`, `web` test + build, `sdk-ts` test + build, Playwright smoke check verifying Settings quickstart tabs).
- Temporary processes terminated, ports verified free, `docs/roadmap/README.md` updated, and Phase 3 committed cleanly.
