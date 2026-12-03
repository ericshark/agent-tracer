# Phase 2 — Production Hardening, Concurrency, Scale & SDK Reliability

**Prerequisite:** Phase 1 completed (`[x]` in [README.md](README.md))  
**DB Migrations:** None  
**Follow protocol in:** [README.md](README.md)

## Goal

Eliminate all 4 High-severity security/reliability risks and remaining Medium backend, SDK, and deployment hardening gaps identified in the audit.

---

## Checklist

### 2.1 Server Security & Event-Loop Protection

- [ ] **Streaming ASGI body-size middleware** (`server/app/main.py`, `server/app/api/ingest.py`, `server/app/schemas/ingest.py`):
  - Add a pure-ASGI `MaxBodySizeMiddleware` wrapping `/v1/*` and `/api/datasets/*/import` that safely parses `Content-Length` (catching `ValueError`) AND counts streamed bytes per chunk before FastAPI/Pydantic reads or parses the body, returning `413 Payload Too Large` immediately when `max_ingest_body_bytes` is exceeded.
  - Cap `IngestRequest.traces` with `Field(default_factory=list, max_length=1000)`.
  - Remove the redundant post-parse `_check_body_size` helper in `server/app/api/ingest.py`.
- [ ] **Harden `SECRET_KEY` & add `MultiFernet` rotation** (`server/app/config.py`, `server/app/main.py`, `server/app/core/security.py`):
  - In production startup (`main.py:lifespan`), reject `"dev-only-secret-change-me"`, `"change-me-to-a-long-random-string"`, and any key shorter than 32 characters.
  - Add optional `secret_key_previous: str | None = None` in `Settings` and remove dead `sync_database_url` property.
  - Use `MultiFernet` in `security.py` with HKDF-SHA256 primary key derivation plus backwards-compatible legacy SHA-256 fallback key (and `secret_key_previous` keys if set) so existing `ProviderCredential` rows decrypt transparently and can be rotated cleanly.
- [ ] **Offload Argon2id off the asyncio event loop & handle duplicate register race** (`server/app/api/auth.py`):
  - Wrap `hash_password` and `verify_password` calls in `await asyncio.to_thread(...)`.
  - Catch `IntegrityError` on `register()` and return `409 Conflict`.
- [ ] **Eliminate ReDoS & CPU stalls in deterministic evaluators** (`server/app/core/evals/builtin.py`, `server/app/core/evals/registry.py`):
  - Protect `regex_match` against catastrophic backtracking: use `google-re2` if a manylinux Python 3.12 wheel resolves cleanly under `uv pip compile --no-build`; otherwise enforce max pattern length (`1024`) and execute regex matching in an isolated bounded worker process with `timeout=0.5s`, returning `EvalResult(value=None, error="Regex evaluation timed out")`.
  - Guard `difflib.SequenceMatcher` in `similarity` for large inputs (offload via `asyncio.to_thread` or cap comparison cleanly so the event loop never stalls).
- [ ] **Bound in-memory `RateLimiter` & harden public endpoints** (`server/app/api/deps.py`, `server/app/api/shares.py`, `server/app/config.py`):
  - Cap `RateLimiter._hits` (e.g., `max_keys=10_000`) and evict expired/oldest keys so memory cannot grow without bound.
  - Add rate limiting (`60 req / 60s` per IP) to `POST /api/share` and `GET /api/share/{token}`.
  - Add optional `auth_trusted_proxy_secret: str | None = None` setting: when configured, trust `X-Forwarded-For` leftmost IP only if the request includes a matching `X-Proxy-Secret` header (preserving existing `auth_client_ip_header` behavior when unset).
- [ ] **Structured production logging, Request IDs & graceful shutdown** (`server/app/logging_config.py`, `server/app/main.py`):
  - Emit structured JSON logs when `ENVIRONMENT=production` (keep human-readable logs in `development`), attaching `request_id` (`X-Request-ID` header propagated/generated per request).
  - Bound shutdown wait on inline `worker` and `retention` tasks (`asyncio.wait_for(..., timeout=15)`) in `lifespan`.
  - Check inline worker task liveness in `/readyz` when `worker_mode == "inline"` (return 503 if the worker crashed).

### 2.2 Server Concurrency, Scalability & Cost Consistency

- [ ] **Fix concurrent `ingest_batch` races & eliminate full-trace JSONB reload** (`server/app/core/ingest.py`):
  - On PostgreSQL: use `INSERT INTO traces ... ON CONFLICT (project_id, trace_id) DO NOTHING` followed by `SELECT ... FROM traces WHERE project_id = :pid AND trace_id IN (...) FOR UPDATE` to serialize concurrent writes to the same trace. On SQLite, catch `IntegrityError` with retry fallback.
  - Query only existing `Span` rows matching the incoming batch's `span_id`s (`Span.span_id.in_(batch_span_ids)`) instead of loading all spans + JSONB payloads of the trace.
  - Recompute `Trace` aggregates (`span_count`, `error_count`, `llm_call_count`, `input_tokens`, `output_tokens`, `cost_usd`, `started_at`, `ended_at`, running count) via a single SQL aggregate query over `spans` after flushing upserts.
- [ ] **Fix keyset pagination ties, `LIKE` escaping & SQL stats/scores aggregation** (`server/app/api/traces.py`, `server/app/api/scores.py`, `server/app/schemas/traces.py`, `server/app/api/datasets.py`):
  - Upgrade `TraceListResponse.next_cursor` to support opaque base64 `(started_at, id)` composite cursors (retaining backwards-compatible ISO datetime `before` query param) so equal-timestamp traces are never skipped across pages.
  - Escape `%`, `_`, and `\` in `q` search with `ilike(pattern, escape="\\")`.
  - Push `project_stats` and `score_summary` bucket aggregations (and `percentile_cont(0.95)`) into PostgreSQL SQL queries, retaining the existing Python aggregation path for SQLite.
  - Stream JSONL export in `GET /api/datasets/{id}/export` using `StreamingResponse` + `Content-Disposition: attachment; filename="<safe-name>.jsonl"`.
- [ ] **Optimize SSE session checks & cap concurrent streams** (`server/app/api/live.py`, `server/app/api/auth.py`):
  - Cache verified `BrowserSession` validity in-process for `5s` (TTL dict) AND call an immediate `invalidate_session(token_hash)` hook from `logout` and `delete_account` so revoked sessions close immediately without querying Postgres on every SSE event.
  - Limit concurrent SSE connections per user (default `20`), returning `429` when exceeded.
- [ ] **Fix `ModelPrice` overrides, LLM client pooling/retries, judge truncation & experiment robustness** (`server/app/core/replay.py`, `server/app/core/experiments.py`, `server/app/core/evals/judge.py`, `server/app/core/llm.py`, `server/app/api/evaluators.py`, `server/app/api/experiments.py`, `server/app/api/projects.py`, `server/app/api/scores.py`):
  - Load project `ModelPrice` table via `build_price_table(...)` and pass it into `estimate_cost(...)` in `replay.py`, `experiments.py`, and `judge.py`.
  - Reuse a shared pooled `httpx.AsyncClient` in `llm.py` (closed cleanly on shutdown) and add exponential backoff retries (up to 3 attempts on `429`/`502`/`503`/`504`/timeout, honoring `Retry-After`) for OpenAI calls.
  - Truncate oversized `input`/`output`/`expected` fields (e.g., `32_000` chars) and escape closing XML tags inside `judge.py:build_prompt`.
  - Run evaluators concurrently (bounded `asyncio.Semaphore(4)`) in `evaluate_trace` and `evaluate_item`.
  - Guard `run_experiment` cleanly if the `Experiment` row was deleted mid-run (return cleanly instead of `AssertionError`), replace $O(N^2)$ `if key not in order` in `compare_experiments` with a `seen` set, and keep `_record_run` trace+item updates atomic or idempotent on retry.
  - Reject duplicate experiment IDs in `GET /api/experiments/compare` (`400 Bad Request`).
  - Handle `IntegrityError` upsert races cleanly in `put_credential`, `put_model_price`, and `put_score_config`.
- [ ] **Harden background job worker & retention loop** (`server/app/core/jobs.py`, `server/app/core/retention.py`):
  - Run `requeue_stale()` periodically inside `worker_loop` (every 5 minutes) and prune `done`/`failed` `Job` rows older than 14 days.
  - Fix multi-lane `_wakeup.clear()` race using a generation counter + explicit `stop.is_set()` check before sleeping.
  - Use `logger.exception("Trace retention cleanup failed")` in `retention.py` and prune expired `BrowserSession` rows and expired/revoked `ShareLink` rows during the daily retention sweep.

### 2.3 Python SDK Reliability & Ergonomics

- [ ] **Fix all 4 `BatchExporter` bugs** (`sdk/src/agent_tracer/exporter.py`):
  - Chunk `_send()` into batches of at most `self._max_batch_size` (enforcing `<= 1000`) so `flush()` never trips server `413`.
  - Retry `429 Too Many Requests` in `post_batch()` (honoring numeric `Retry-After` up to 10s with exponential backoff + jitter).
  - Replace shared `self._flush_done` with per-call `_FlushRequest(event=threading.Event())` sentinels and bounded `self._queue.put(req, timeout=...)` so `flush()`/`shutdown()` cannot deadlock when the queue is full and concurrent `flush()` calls never race.
  - Call `atexit.unregister(self.shutdown)` inside `shutdown()`.
- [ ] **SDK client, typing & experiment ergonomics** (`sdk/src/agent_tracer/client.py`, `sdk/src/agent_tracer/experiments.py`, `sdk/src/agent_tracer/py.typed` [NEW], `sdk/pyproject.toml`):
  - In `_finish_span`, auto-close only implicit traces; let explicit `with tracer.trace(...)` close in its own `finally:` block so sibling root spans do not prematurely mark the trace `ok`.
  - Add `__enter__` / `__exit__` context manager methods on `AgentTracer`.
  - Add `async_experiment()` for native async tasks running on the caller's event loop, and add optional `ui_base_url` for `ExperimentResult.url`.
  - Add PEP 561 `py.typed` marker and package data config in `sdk/pyproject.toml`.

### 2.4 Deployment Security Headers, Containers & CI Gates

- [ ] **Harden `web/vercel.json`, `web/nginx.conf`, and Dockerfiles** (`web/vercel.json`, `web/nginx.conf`, `web/Dockerfile`, `server/Dockerfile`, `docker-compose.yml`):
  - Add global `source: "/(.*)"` security headers in `web/vercel.json`: `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`, and a tight `Content-Security-Policy` allowing `'self'`, inline theme script hash/policy, and Google Fonts (`fonts.googleapis.com`, `fonts.gstatic.com`).
  - Re-add server security headers inside `location /assets/` in `web/nginx.conf`.
  - Switch `web/Dockerfile` to `nginxinc/nginx-unprivileged:1.27-alpine` listening on port `8080` (update `web/nginx.conf` `listen 8080` and `docker-compose.yml` `${WEB_PORT:-3000}:8080`).
  - Update `server/Dockerfile` `HEALTHCHECK` URL from `/healthz` to `/readyz`.
- [ ] **Upgrade CI workflow** (`.github/workflows/ci.yml`):
  - Add pytest coverage reporting (`pytest-cov`, `--cov=app --cov-fail-under=75` on server).
  - Add a headless Playwright E2E smoke test job verifying boot → seed → login → overview → trace waterfall → simulated replay.
- [ ] **Regenerate `server/requirements.lock`** if any dependency was added to `server/pyproject.toml` (using `uv pip compile --python-version 3.12 --generate-hashes --no-build`).

---

## Phase 2 Completion Criteria

- Every checkbox above is `[x]`.
- New tests added and passing:
  - `server/tests/test_hardening.py`: chunked body > limit → `413`, `traces` > 1000 → `422`, ReDoS protection, concurrent `ingest_batch` calls for same `trace_id`, keyset pagination tie test, `MultiFernet` rotation decrypting legacy ciphertext, `ModelPrice` consistency across ingest/replay/experiment/judge, rate limiter eviction, public share rate limit, session/share/job cleanup.
  - `sdk/tests/test_exporter.py`: flush > `max_batch_size` chunking, `429` retry + `Retry-After`, concurrent `flush()`, full-queue non-deadlock, `atexit` unregister, sibling root spans in `test_sdk.py`, `async_experiment` in `test_experiments.py`.
- All standard verification gates in [README.md](README.md) pass (`pytest` server + SDK, `ruff`, `pip check`, `web` test + build, Playwright smoke test).
- Temporary processes terminated, ports verified free, `docs/roadmap/README.md` updated, and Phase 2 committed cleanly.
