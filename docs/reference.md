# Agent Tracer reference

[Project overview and Docker setup](../README.md). Commands below start from the
repository root unless stated otherwise. API examples use port 8001; match it to
your running server.

## Live demo

Start the stack using the root README, then create a virtual environment and
install the SDK (or reuse your local development environment):

```bash
python3 -m venv .venv && .venv/bin/pip install -e sdk
export AGENT_TRACER_API_KEY='at_replace_with_your_key' # From the seed output.
export AGENT_TRACER_BASE_URL=http://localhost:8001
.venv/bin/python sdk/examples/demo_agent.py --runs 2 --fail
```

Keep the Traces page open while it runs — new runs appear and complete in real
time, and the last one fails at the tool step so you can walk the debugging flow
below.

## Debugging workflow

1. **Traces** — the project overview shows KPI tiles (volume, error rate, p95
   latency, spend), a traces-over-time chart, and the live-updating trace list.
   Click the failing `research-agent` run (✕ Error).
2. **Timeline** — the waterfall shows the span tree with per-kind colors and
   timing bars. The failed `query_metrics` tool span is marked ✕; the inspector
   opens on its **Error** tab with the exception type, message, and stack trace.
3. **Inspect the LLM call** — select the `plan` span: the **Input** tab renders
   the chat messages (system + user), **Output** the assistant reply, with model,
   token counts, and cost in the header.
4. **Replay** — on an LLM span, open **Replay** and hit _▶ Replay step_. The step
   re-runs with its recorded input — or edit the prompt first. Replays never
   execute tools and never modify the original trace. With no provider key the
   offline simulator answers; add an Anthropic/OpenAI key under _Settings →
   Replay credentials_ to replay against the real model.
5. **Compare** — back on the trace list, press _Compare_ on the failed run, then
   on a successful one. The diff aligns both span trees and shows what changed:
   status flips, missing steps, output/input drift, latency/token/cost deltas.
6. **Share** — from a trace, _Share → Create link_ mints a revocable, expiring
   read-only URL (`/share#<256-bit-token>`) with a mandatory expiry (24 hours,
   7 days, or 30 days). The token stays in the URL fragment and the public view
   exposes aggregate trace metrics only (duration, span count, error count, LLM
   calls, and token totals — no prompts, outputs, or spans) without requiring an
   account.

## Local development (without Docker)

Prerequisites: Python 3.11+, Node.js 22.12+, npm, and make. The example below
uses SQLite; PostgreSQL 14+ is also supported.

### Install dependencies

```bash
make install
```

This creates the root `.venv`, installs the server and SDK with development
dependencies, and installs web dependencies. The manual equivalent is:

```bash
python3 -m venv .venv
.venv/bin/pip install -e "server[dev]" -e "sdk[dev]"
(cd web && npm ci)
```

### Configure the API

Create `server/.env` with:

```dotenv
DATABASE_URL=sqlite+aiosqlite:///dev.db
ENVIRONMENT=development
CORS_ORIGINS=http://localhost:5174,http://127.0.0.1:5174
```

The local API and migration commands run from `server/`, so the SQLite database
is `server/dev.db`. They read `server/.env`; Docker Compose instead reads the
root `.env`. Exported environment variables override file values.

| Variable       | Default                                                          | Purpose                                                        |
| -------------- | ---------------------------------------------------------------- | -------------------------------------------------------------- |
| `DATABASE_URL` | `postgresql+asyncpg://tracer:tracer@localhost:5432/agent_tracer` | Async SQLAlchemy connection URL; SQLite also works.            |
| `SECRET_KEY`   | `dev-only-secret-change-me`                                      | Encrypts provider keys; replace for production. |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173`                    | Comma-separated allowed frontend origins.                      |
| `ENVIRONMENT`  | `development`                                                    | Production rejects the default secret.                         |
| `LOG_LEVEL`    | `INFO`                                                           | Backend log verbosity.                                         |
| `DEFAULT_JUDGE_MODEL` | `claude-opus-5-5`                                         | Model used by LLM-judge evaluators unless overridden.          |
| `WORKER_MODE`  | `inline`                                                         | `inline` runs background jobs in the API process; `external` expects `python -m app.worker`; `off` disables them. |
| `OPENAI_PROVIDER_HOSTS` | `""`                                                    | Optional comma-separated custom HTTPS hosts allowed for OpenAI-compatible provider URLs. |
| `ANTHROPIC_PROVIDER_HOSTS` | `""`                                                 | Optional comma-separated custom HTTPS hosts allowed for Anthropic provider URLs. |
| `GEMINI_PROVIDER_HOSTS` | `""`                                                    | Optional comma-separated custom HTTPS hosts allowed for Google Gemini provider URLs. |

For PostgreSQL, create the database with `createdb agent_tracer` using your local
PostgreSQL tools and credentials. Replace the SQLite URL in `server/.env` with
`postgresql+asyncpg://USER:PASSWORD@localhost:5432/agent_tracer`, using your database
username and password.

### Migrate, seed, and run

```bash
make migrate
make seed
```

Seeding prints the demo login and a fresh SDK API key.

In terminal 1, from the repository root:

```bash
cd server
../.venv/bin/python -m uvicorn app.main:app --reload --port 8001
```

In terminal 2, from the repository root:

```bash
cd web
VITE_API_PROXY_TARGET=http://localhost:8001 npm run dev -- --port 5174
```

Open the URL Vite prints. If a port is occupied, increment it, updating
`VITE_API_PROXY_TARGET` for an API change and `CORS_ORIGINS` for a frontend change.
Stop both servers with Ctrl+C. The `make dev-api` and `make dev-web` shortcuts
use ports 8000 and 5173; the explicit commands above select the development ports.

No broker is required: live streaming uses in-process asyncio pub/sub, the SDK
batches in a background thread inside the instrumented application, and
background jobs are rows in the `jobs` table run by a worker inside the API
process. To move them out of the API process, set `WORKER_MODE=external` and run
`cd server && ../.venv/bin/python -m app.worker`.

## Using the Python SDK

See the [SDK quick start](../sdk/README.md) for installation, environment
configuration, and a complete example. A trace represents one agent run; nested
`agent`, `llm`, and `tool` spans describe its steps.

The SDK uses W3C-format trace/span IDs and depends only on `httpx`. Trace options
include `session_id` and `metadata`; use `tracer.span(kind=...)` for a generic span.

To wrap an existing model call, use this integration pattern inside a trace.
`messages`, `model_name`, and `call_model` come from your application; adapt the
response fields to your provider's SDK:

```python
with tracer.llm(model=model_name, messages=messages) as llm:
    reply = call_model(messages)
    llm.set_output({"role": "assistant", "content": reply.text})
    llm.set_usage(
        input_tokens=reply.usage.input_tokens,
        output_tokens=reply.usage.output_tokens,
    )
```

The decorator form wraps synchronous, asynchronous, and streaming generator functions (`yield` / `async yield` keeps the span open across chunks and records TTFT automatically on the first yielded chunk):

```python
@tracer.observe(kind="TOOL")
def lookup_order(order_id: str):
    return orders[order_id]  # Your application's order store.
```

**Client-side PII & secret redaction:** pass `redact=True` to `AgentTracer(...)` to scrub Bearer tokens, API keys (`sk-…`, `sk-ant-…`, `at_…`, AWS `AKIA…`), email addresses, SSNs, and Luhn-valid credit card numbers before payloads leave the host process. Pass any custom `Callable[[Any], Any]` to apply your own redaction rules.

**One-line auto-instrumentation:** all provider instrumentors use lazy imports (keeping `httpx` as the only hard dependency), are idempotent, and return a handle with `.uninstrument()`:

```python
tracer.instrument_openai()              # chat.completions.create & responses.create (sync/async/stream)
tracer.instrument_anthropic()           # messages.create & messages.stream (sync/async)
tracer.instrument_google_genai()        # models.generate_content[_stream] (sync/async)

# LangChain / LangGraph callbacks and MCP tools:
from agent_tracer import AgentTracerCallbackHandler, instrument_mcp_tool

handler = AgentTracerCallbackHandler(tracer)

@instrument_mcp_tool(tracer)
async def fetch_ticket(ticket_id: str): ...
```

Spans record exceptions automatically (type, message, stack trace), mark the span
and trace as errored, and re-raise. Also available: `tracer.chain()`,
`tracer.retriever()`, `span.set_attribute()`, `span.add_event()`,
`tracer.flush()` for short-lived scripts, and `agent_tracer.current_span()`.
Telemetry is exported by a daemon thread in batches. Call `tracer.flush()` and
`tracer.shutdown()` before a short script exits. The SDK becomes a no-op if no
API key is set.

**Cost tracking:** send token counts and the server prices them from a built-in
model table (Anthropic, OpenAI, and common OSS models); pass
`span.set_usage(cost_usd=…)` to override. `input_tokens` means uncached input:
report `cache_read_tokens` and `cache_creation_tokens` separately so they are
priced at cache rates. Add or override a model's price per project with
`PUT /api/projects/{id}/model-prices` (matched by model-name prefix).

**Slicing dimensions:** `tracer.trace(..., user_id=, tags=, environment=,
release=)` — or set `AGENT_TRACER_ENVIRONMENT` / `AGENT_TRACER_RELEASE` once.
The trace list filters on `user_id` and `environment`. For streamed model calls,
`span.mark_first_token()` records time-to-first-token.

**Scores:** attach quality signals — a number, a boolean, or a label — to a
span or a whole trace. They show up as chips on the trace list, in the span
inspector's **Scores** tab (where you can also annotate by hand), and as trends
in the overview's Quality card.

```python
with tracer.trace("support-run") as trace:
    with tracer.llm(model=model_name, messages=messages) as llm:
        ...
        llm.score("groundedness", 0.92)
    trace.score("resolved", True)

# Later, e.g. when the user clicks thumbs-down (idempotent via external_id):
tracer.score("user_feedback", False, trace_id=saved_trace_id, external_id=feedback_id)
```

Without the SDK, `POST /v1/scores` with `{"trace_id", "name", "value"}` and a
key that has the `write` scope. Filter the trace list by score with
`?score_name=…&score_min=…&score_max=…`.

**Datasets:** collections of test cases (an input, and optionally the output
you expect). Build them four ways: **+ Dataset** on any span in the inspector
(captures its recorded input and output — fix the expected output, and a
production failure becomes a regression test), **Starter packs** on the Datasets
page (one-click adversarial attack suites for prompt injection, secret
exfiltration, and tool misuse via `/api/dataset-templates` and
`POST /api/projects/{id}/datasets/from-template`), **Import** a JSONL or CSV
file on the dataset page, or the SDK:

```python
tracer.datasets.create("billing-questions")
tracer.datasets.add_items("billing-questions", [
    {"input": {"question": "How do I get a refund?"}, "expected_output": "…"},
    ("Where is my invoice?", "Under Settings → Billing."),  # (input, expected) pair
])
dataset = tracer.datasets.get("billing-questions")  # .items -> input / expected_output
```

**Evaluators:** an evaluator turns a run into a score. Create them under
**Evaluators** from three families: deterministic checks (exact match, contains,
regex, valid JSON, JSON Schema, similarity, latency/cost/token budgets,
`no_canary_leak` across outputs and tool args), trajectory checks that read the
agent's tool calls (tool sequence, required or forbidden tools, tool arguments,
step budget, loops, redundant calls, tool success rate), and LLM judges
(correctness, faithfulness, claim-level `unsupported_claims` groundedness check,
relevance, helpfulness, safety, `injection_resistance`, task completion, or your
own rubric). Judges use the project's Anthropic, OpenAI, or Gemini key (model set
by `DEFAULT_JUDGE_MODEL`, default `claude-opus-5-5`, or per evaluator). Without a
key they fall back to a crude local heuristic and mark the result
`[simulated judge]` — fine for trying the workflow, not for real quality
decisions.

**Experiments:** run a target over a dataset and score every result.

- From the dashboard (**Experiments → New experiment**): pick a dataset, a model
  and a prompt. `{{input}}` / `{{input.field}}` insert the test case; leave the
  prompt blank to replay recorded model calls unchanged on a different model.
- From code, with your own agent as the task:

```python
from agent_tracer import AgentTracer, evaluator

tracer = AgentTracer()

@evaluator
def cites_a_source(output):
    return "http" in output            # number, bool, label, or (value, comment)

result = tracer.experiment(
    "agent-v2",
    dataset="billing-questions",
    task=lambda case: my_agent(case["question"]),
    evaluators=[cites_a_source],                    # run in your process
    server_evaluators=["correctness", "used-search"],  # configured in the dashboard
)
print(result.scores)   # {"cites_a_source": 0.9, "correctness": 0.84, "used-search": 1.0}
```

Each task call is traced, so results link to a waterfall and trajectory
evaluators can check which tools ran. Select two or more experiments and press
**Compare**: the first is the baseline, and each score shows the paired change,
how many cases improved or regressed, and a 95% bootstrap interval (marked
*inconclusive* when it includes zero). Experiment traces carry
`environment=experiment` and are excluded from the overview's list, stats and
Quality card; see them with `?environment=experiment`.

**API key scopes:** keys carry `ingest`, `read` and `write` scopes (all three by
default). Create an ingest-only key for production services by passing
`"scopes": ["ingest"]` when creating the key.

### Platform capabilities (Sessions, Gemini/Playground, Online Evals & Alerts, FTS, RBAC)

- **Run outcomes & TraceDuel comparison:** attach `git` provenance (`branch`,
  `base_branch`, `commit_sha`, `diff_url`, unified `patch`, file/line stats) and
  `test_results` (`status`, `passed`, `failed`, `skipped`, `coverage_pct`,
  `failed_tests`, `command`) on traces via `trace.set_git_info(...)` /
  `trace.set_test_results(...)` (Python & TypeScript SDKs) or top-level ingest
  fields. Trace Detail and side-by-side Trace Compare display test results,
  coverage/cost/latency verdicts, branch links, and an inline diff viewer.
- **Span-level prompt revision linkage:** pass `prompt_name` / `prompt_revision`
  on `tracer.llm(...)` or `span.set_prompt(...)` (or `prompt.name` /
  `prompt.revision` span attributes). Revisions display in the Span Inspector,
  carry into Replay/Playground experiment promotions, and filter traces via
  `?prompt_revision=`.
- **Multi-turn Sessions & User Analytics:** pass `session_id` and `user_id` on
  traces to view conversation threads under **Sessions** (`/api/projects/{id}/sessions`,
  `/api/projects/{id}/sessions/{session_id}`) and per-user volume, error rate,
  token totals, and spend under the **Users** tab (`/api/projects/{id}/users`).
- **Google Gemini, Multi-Model Replay & Prompt Playground:** configure an
  Anthropic, OpenAI-compatible, or Google Gemini key under *Settings → Model
  provider credentials* (Gemini uses direct REST calls to
  `v1beta/models/{model}:generateContent` with `x-goog-api-key`, structured JSON
  schema support, tool call extraction, and cached token accounting; built-in
  pricing includes Gemini 2.5, GPT-5, GPT-4.1-nano, o4-mini, and DeepSeek).
  Use **Side-by-side compare** in the span Replay panel or the standalone
  **Playground** (`/projects/{id}/playground`, `POST /api/projects/{id}/playground/run`)
  to run a prompt with `{{variable}}` substitution across 1–3 models concurrently
  and promote winning prompts directly into **Experiments**.
- **Online Evaluators & Real-Time Webhook Alerts:** attach auto-run rules
  (`/api/projects/{id}/online-eval-rules`) to any evaluator to score completed
  live traces using deterministic SHA-256 hash sampling on `trace_id` with
  optional trace-name, environment, and status filters. Configure threshold
  alerts under *Settings → Real-time webhook alerts* (`error_rate`,
  `p95_latency_ms`, `cost_usd`, or `score_mean`). The background worker evaluates
  enabled rules every 60s with per-rule cooldowns and delivers HTTPS-only,
  SSRF-validated webhooks (rejecting private, loopback, link-local, multicast,
  and reserved IPv4/IPv6 destinations) with optional HMAC-SHA256
  `X-Agent-Tracer-Signature` headers.
- **Full-Text Span Search & Saved Views:** switch the TopBar search box to
  **Spans** (`/api/projects/{id}/search`) to search span names, models, errors,
  and inputs/outputs (`tsvector` + GIN index with `websearch_to_tsquery` and
  `ts_headline` on PostgreSQL; escaped `ILIKE` fallback on SQLite) and jump
  directly to `/projects/{id}/traces/{trace_pk}?span={span_id}`. Save frequent
  overview filter combinations as named pills via `/api/projects/{id}/views`.
- **Team Workspaces, RBAC & Audit Trail:** every user gets a personal workspace
  on registration and can create additional workspaces, invite teammates via
  one-time expiring links (`/api/orgs/{id}/invites`, `/api/invites/accept`), and
  assign roles: `viewer` (read-only), `member` (annotations, datasets, replay,
  playground, evaluators, experiments, shares, saved views), and `admin`/`owner`
  (API keys, credentials, model prices, score configs, alerts, online eval rules,
  project settings/delete, team & invites). Security-sensitive actions are
  recorded in the immutable workspace **Audit Log** (`/api/orgs/{id}/audit-logs`).

### Sending a sample trace without the SDK

Requires curl and OpenSSL. Replace the placeholder API key with your own.

```bash
curl -X POST http://localhost:8001/v1/ingest \
  -H "Authorization: Bearer at_…" -H "Content-Type: application/json" \
  -d '{"spans": [{"trace_id": "'"$(openssl rand -hex 16)"'",
                  "span_id": "'"$(openssl rand -hex 8)"'",
                  "name": "hello-world", "kind": "AGENT", "status": "ok",
                  "started_at": "2026-08-04T12:00:00Z",
                  "ended_at": "2026-08-04T12:00:01Z",
                  "input": {"question": "hi"}, "output": {"answer": "hello"}}]}'
```

### CI/CD evaluation gate CLI & GitHub Action

Run experiments and enforce quality gates in CI using the `agent-tracer eval` CLI (comparing against a baseline via `GET /v1/experiments/compare`):

```bash
agent-tracer eval \
  --module my_agent.app:run \
  --dataset billing-questions \
  --name pr-142 \
  --server-evaluators correctness \
  --baseline <baseline-experiment-id> \
  --min-score correctness=0.85 \
  --fail-on-regression \
  --markdown-out eval-report.md
```

To use a shared baseline, open a completed dataset run and choose **Approve as baseline**. Use `--baseline approved` in CI. Approval replaces the previous choice for that project and dataset. Deleting the approved run clears the selection. Explicit experiment IDs still work.

Give inline rows stable, unique `case_id` strings (TypeScript `caseId`). Without IDs, the comparison matches unique inputs and marks repeated inputs ambiguous. Edited inputs, expectations or case metadata and added, removed or ambiguous cases contribute to run means only. Coverage counts comparable cases and those sharing a numeric or boolean score. A requested regression gate with no scored pairs reports **inconclusive** and exits `1`. For threshold-only workflows omit the regression flag or set the action input `fail-on-regression` to false.

Run definition shows the case revision, saved server evaluator configurations and Git metadata. Prompt runs hash the system and message templates. Supply `metadata.prompt_revision` to display an external revision. For local evaluators, declare non-secret parameters with `@evaluator("quality", config={"threshold": 0.8})` or TypeScript’s evaluator `config` field. This records parameters for inspection. Keep the function code in version control. Older runs retain their saved examples and show unknown for missing definitions.

Exits `1` when any score drops below `--min-score` or shows a statistically significant regression against `--baseline` (95% bootstrap CI upper bound `< 0`). A reusable composite GitHub Action is included at `.github/actions/eval-gate/action.yml` to write the Markdown table to `$GITHUB_STEP_SUMMARY` and optionally comment on pull requests via `gh`.

### TypeScript / JavaScript SDK (`@agent-tracer/sdk`)

`sdk-ts/` provides a zero-dependency TypeScript/JavaScript SDK with dual ESM + CommonJS exports, Node `AsyncLocalStorage` context propagation (with browser/Edge fallback), `BatchExporter` chunking & `429` retry handling, client-side PII redaction, datasets/experiments, and `instrumentOpenAI` / `instrumentAnthropic` helpers. See [`sdk-ts/README.md`](../sdk-ts/README.md).

### OpenTelemetry / OpenInference apps

Point an [OpenInference](https://github.com/Arize-ai/openinference) or standard OpenTelemetry GenAI OTLP/HTTP exporter at Agent Tracer — `<endpoint>/v1/traces` natively supports both `application/x-protobuf` and `application/json` with optional `Content-Encoding: gzip` (decompressed size bounded by `MAX_INGEST_BODY_BYTES`):

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:8001
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer at_…"
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf   # or http/json
export OTEL_EXPORTER_OTLP_COMPRESSION=gzip
```

`openinference.span.kind`, `gen_ai.operation.name` (`chat`, `text_completion`, `execute_tool`, `embeddings`, `invoke_agent`), `gen_ai.system`, `llm.model_name` / `gen_ai.request.model`, `llm.token_count.*`, `gen_ai.usage.*` (including `cache_read_input_tokens` and `cache_creation_input_tokens`), `resource.attributes` (`service.name`, `service.version`, `deployment.environment[.name]`), `input.value` / `output.value`, and exception events are mapped onto native trace and span fields.

## Running the tests

After installing local development dependencies:

```bash
make test        # All suites.
make lint        # Ruff over server and SDK.
make test-server # Server tests; SQLite by default.
make test-sdk    # SDK tests.
make test-web    # Frontend tests.
(cd web && npm run build) # Includes TypeScript checks.
```

To run server tests against PostgreSQL instead, set `TEST_DATABASE_URL` to a
PostgreSQL test database, then run `make test-server`.

CI (GitHub Actions, `.github/workflows/ci.yml`) runs on every push/PR: lint,
server tests on SQLite **and** PostgreSQL, an Alembic upgrade/downgrade/upgrade
round-trip, SDK tests on Python 3.9 and 3.12, frontend type-check + tests +
production build, and both Docker image builds.

## Building for production & deploying

The Docker images are the production build:

- `server/Dockerfile` — Python 3.12-slim, non-root user, container healthcheck;
  applies migrations on boot, then serves uvicorn on :8000.
- `web/Dockerfile` — Node build stage → nginx serving the static SPA and
  reverse-proxying `/api` + `/v1` same-origin (SSE-safe: buffering off).

On a Docker host, use the [Docker setup](../README.md#run-locally). Set a strong
`SECRET_KEY` and `POSTGRES_PASSWORD` in the root `.env`; change `DEMO_PASSWORD`
if you seed demo data. Generate a secret with:

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
```

Put your TLS terminator (Caddy, Traefik, an ALB…) in front of the `web`
service — it already forwards everything the API needs. For a managed database,
update the API service's `DATABASE_URL` in `docker-compose.yml` and remove the
`db` service and its dependencies. The existing Compose file constructs its
connection URL directly; setting `DATABASE_URL` in the root `.env` alone does
not override it. Frontend-only builds are
`cd web && npm run build` → static files in `web/dist/`.

Production behavior:

- passwords hashed with Argon2id; API keys stored as SHA-256 hashes (shown once)
- Revocable eight-hour browser sessions in HttpOnly cookies; auth endpoints rate-limited per IP
- replay provider keys encrypted at rest (Fernet key derived from `SECRET_KEY`)
- share links use 256-bit random tokens passed in the URL fragment (`/share#<token>`),
  require an explicit expiry, can be revoked at any time, and expose aggregate trace
  metrics only
- ingest payloads validated and size-capped (10 MiB / 1000 spans per batch,
  oversized individual values truncated)
- security headers + restrictive CORS; `/healthz` (liveness) and `/readyz`
  (DB readiness) for orchestration
- request logging with latency; the API refuses to boot in production with the
  default secret

## Layout and design decisions

```text
server/   FastAPI app — api/ (routes), core/ (ingest, otlp, replay, diffing,
          events, pricing, security), models.py, seed.py, alembic/, tests/
sdk/      agent-tracer-sdk — src/agent_tracer/, examples/demo_agent.py, tests/
web/      React SPA — src/pages/, src/components/, src/lib/, src/test/
```

### Key design decisions

- **Span upserts make the live view work.** The SDK ships a span at _start_
  (status `running`) and completes it later; the server upserts by
  `(trace, span_id)` and recomputes trace aggregates in the same transaction.
  Live clients get SSE events only after commit.
- **SSE over in-process pub/sub** — no Redis/queue to operate at v1; the broker
  is a small interface that could swap to Redis for multi-worker deployments.
- **Replay is deliberately side-effect-free**: it re-executes exactly one model
  call with recorded/edited input, storing attempts separately from the trace.
  A deterministic offline simulator keeps the workflow usable without provider
  keys (and in the demo).
- **Trace comparison aligns spans by (name, kind) per tree level** — built for
  the "this run failed, that one worked, what changed?" question, surfacing
  status flips, structural drift, and input/output/latency/token deltas.

## Troubleshooting

| Symptom                                        | Fix                                                                                                                                                                            |
| ---------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `SECRET_KEY must be set in production` on boot | Set a real `SECRET_KEY` in `.env` (see `.env.example`).                                                                                                                        |
| `set SECRET_KEY in .env` from docker compose   | You skipped `cp .env.example .env`.                                                                                                                                            |
| API can't reach Postgres locally               | Check `DATABASE_URL` uses `postgresql+asyncpg://` and the DB exists (`createdb agent_tracer`). `pg_isready` should say _accepting connections_.                                |
| `password authentication failed` in Docker     | Changing `POSTGRES_PASSWORD` does not update an existing database volume. Restore the prior value or update the database role's password inside PostgreSQL.                    |
| SDK sends but nothing appears                  | Wrong key or URL: the SDK logs `collector rejected batch (401)` warnings. Regenerate a key in _Settings → API keys_; check `AGENT_TRACER_BASE_URL`. Revoked keys are rejected. |
| Short script exits before traces arrive        | Call `tracer.flush()` (the demo script does).                                                                                                                                  |
| Live badge shows _Offline_                     | The SSE stream reconnects automatically; if it persists behind your own proxy, disable response buffering for `/api` (see `web/nginx.conf`).                                   |
| Vite dev server hits the wrong API port        | From `web/`, set `VITE_API_PROXY_TARGET` to the API URL and run `npm run dev -- --port 5174`.                                                                                  |
| Login says invalid email for the seeded user   | Use `demo@agenttracer.dev` (address validation rejects reserved TLDs like `.local`).                                                                                           |
| `429 Too many attempts` on login               | Per-IP rate limit on auth endpoints — wait 60s.                                                                                                                                |
| Replay says no provider key                    | Add one under _Settings → Replay credentials_, or pick the _Simulation_ provider.                                                                                              |
| Docker host port already taken                 | Set `WEB_PORT` / `API_PORT` in `.env`.                                                                                                                                         |

### Vercel, Render, and Supabase

Connect both hosting projects to GitHub `main`. Vercel uses the `web/` root
and its Vite preset. The same-origin rewrite proxies both HTTP requests and
live events to Render. See [deployment notes](DEPLOYMENT.md) for the rollout.
The Render Blueprint
builds from `server/` and starts one worker on Render Free. Run the reviewed
Alembic migrations separately before deploying a revision that needs them. Set
`CORS_ORIGINS` to the production Vercel origin and keep the generated
`SECRET_KEY` stable across deployments.

Use a dedicated Supabase project with its Data API disabled. Set Render's
`DATABASE_URL` to the asyncpg session-pooler URL with verified TLS
(`ssl=verify-full`). Keep that URL in Render secrets. Review the migration
before releasing and verify `/readyz`, cross-account isolation, an SDK ingest,
a dashboard live update, and simulated replay before inviting users. Render Free
sleeps after inactivity, so the first request can take about a minute.
