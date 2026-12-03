# Agent Tracer — Audit Remediation & Next-Level Roadmap

Single source of truth for executing the four-phase roadmap from the December 2026 full-project audit.

## Phase Status

Mark a phase `[x]` only when every task in its phase file is `[x]`, all verification gates pass, and the phase commit is recorded below.

| Status | Phase | Spec | DB Migrations | Commit | Notes |
|---|---|---|---|---|---|
| `[x]` | Phase 1 — Quick Wins, Bug Fixes, A11y & Built-In UI Unlocks | [phase-1-quick-wins.md](phase-1-quick-wins.md) | None | recorded in git log | Complete (2026-12-03) |
| `[x]` | Phase 2 — Production Hardening, Concurrency, Scale & SDK Reliability | [phase-2-hardening.md](phase-2-hardening.md) | None | recorded in git log | Complete (2026-12-03) |
| `[x]` | Phase 3 — DX & Ecosystem (Auto-Instrument, OTLP Proto, Redaction, CI CLI, TS SDK) | [phase-3-ecosystem.md](phase-3-ecosystem.md) | None | recorded in git log | Complete (2026-12-03) |
| `[ ]` | Phase 4 — Flagship Platform (Sessions, Gemini/Playground, Online Evals & Alerts, FTS, RBAC) | [phase-4-platform.md](phase-4-platform.md) | Yes (3 Alembic revisions) | — | Ready to start |

---

## Standard Phase Execution Protocol

Every agent picking up work from this roadmap follows these steps in order:

1. **Select active phase** — Pick the first phase marked `[ ]` in the table above (unless the user named a specific phase). Read **only** that phase's spec file to keep context focused.
2. **Check starting state** — Run `git status -sb` and `git log -n 5 --oneline` to inspect recent phase commits and any handoff notes at the bottom of this file.
3. **Implement every unchecked `[ ]` item in the active phase** — Keep changes scoped to the active phase. Match existing code conventions (FastAPI + async SQLAlchemy, centralized authz in `server/app/api/access.py`, Tailwind CSS tokens in `web/src/index.css`). Write or update unit/integration tests for every new behavior and bug fix.
4. **Regenerate lockfiles when dependencies change** — If `server/pyproject.toml` changes, regenerate `server/requirements.lock` using:
   ```bash
   ~/.local/bin/uv pip compile --python-version 3.12 --generate-hashes --no-build server/pyproject.toml -o server/requirements.lock
   ```
   (Fallback if `uv` is in `PATH`: `uv pip compile ...`.) Confirm `.venv/bin/python -m pip check` is clean.
5. **Run all verification gates** — Execute every check below and confirm zero failures before marking the phase done:
   ```bash
   .venv/bin/python -m pytest -q server/tests
   .venv/bin/python -m pytest -q sdk/tests
   .venv/bin/ruff check server sdk
   .venv/bin/python -m pip check
   ```
   ```bash
   # Ensure node/npm is on PATH (e.g. ~/.nvm/versions/node/*/bin if non-interactive shell)
   (cd web && npm run test && npm run build)
   ```
   - **Phase 3+:** also run `(cd sdk-ts && npm test && npm run build)`.
   - **Phase 4 (or any migration):** also verify Alembic upgrade/downgrade/upgrade cleanly against a fresh SQLite DB (and PostgreSQL if `TEST_DATABASE_URL` is configured).
   - **UI / E2E phases (all phases touching `web/`):** run a headless Playwright (`PW_HEADLESS=true`) check against a temporary seeded SQLite API + `vite preview` (desktop `1440×900` & mobile `390×844`), confirming zero JS page errors, zero unexpected 4xx/5xx responses, zero horizontal overflow, and visually inspecting screenshots of changed pages.
6. **Clean up temporary processes & files** — Terminate every temporary server/watcher started for verification, verify their ports are free (`ss -tlnp`), and remove any temp DB files.
7. **Update completion markings & handoff notes**:
   - Mark completed items `[x]` inside the active phase file.
   - Mark the phase `[x]` in the Phase Status table above (leave Commit as `pending` until step 8, or record commit details right after committing — better: update checkboxes, commit code + roadmap update together, or record the short SHA in the Handoff Log in the same/follow-up commit; keep working tree clean).
   - Append a concise entry under **Handoff Log** below with: date, phase, key decisions/deviations, any new env vars or migrations, and any gotchas for the next agent.
8. **Commit cleanly** — Stage only task-related files (never `.env`, temp DBs, or secrets). Create a clear commit for the phase (do **not** push unless the user explicitly authorized pushing).
9. **Report completion** — Follow the completion format, report branch + short commit hash + commit message + upstream status, and state which phase is next (or confirm the roadmap is complete).

---

## Shared Environment Gotchas

- **Python binaries in `.venv`:** Run `.venv/bin/python -m pytest`, `.venv/bin/python -m alembic`, `.venv/bin/python -m pip`, and `.venv/bin/ruff` (avoid bare `.venv/bin/pip` or `.venv/bin/alembic` wrappers if their shebangs point to an older path).
- **Node/npm in non-interactive shells:** Node lives under `~/.nvm/versions/node/` (e.g. `v24.23.0/bin`); prepend it to `PATH` if `npm` is not found.
- **Playwright + SSE routes:** Pages that open SSE (`Overview`, `Experiments`, `ExperimentDetail`, running `TraceDetail`) never reach Playwright `networkidle` — use `wait_until="domcontentloaded"` + explicit element waits.
- **Deployment safety:** Never push, deploy, or alter production Supabase/Render/Vercel settings during phase execution. For Phase 4 migrations, note required production `alembic upgrade head` steps in `docs/DEPLOYMENT.md` and the Handoff Log.

---

## Handoff Log

- **2026-12-03 — Roadmap initialized (baseline `5b3d2cf`):** All 138 existing tests pass (84 server, 27 SDK, 27 web), `ruff` clean, `vite build` clean, `npm audit` 0 vulnerabilities. Ready for Phase 1.
- **2026-12-03 — Phase 1 completed:** Fixed production landing demo-credential leak, hero `.live-dot`, added Datasets/Evaluators/Experiments feature cards, `ErrorBoundary` + 404 view, `ReplayPanel` span key reset, `SpanInspector` active tab border + inline "Run evaluators" modal, `JsonView` Anthropic/OpenAI `tool_calls` rendering, `TraceDetail` error state/span reset/delete modal, `TracesChart` integer Y-axis ticks, `TraceTable` `whitespace-nowrap`, SVG favicon, and SSE terminal 403/404 handling + multi-line `data:` concatenation. Surfaced full Settings CRUD (Project settings, API key scopes, Model Prices, Score Configs + typed `ScoresPanel`, mutation error banners, confirm modals), Evaluators Edit + Dry Run, and Overview debounced search/filters/keyset pagination + ExperimentDetail pagination. Upgraded WCAG 2.2 AA accessibility (`Waterfall` `role="tree"`/`treeitem` keyboard navigation, `Modal` focus trap/restoration, `Menu` arrow/Home/End keys, safe `CopyButton`, `--text-muted` contrast + `:focus-visible`). Fixed mobile grid overflow (`grid-cols-[minmax(0,1fr)]`) on Overview & TraceDetail caught by Playwright. Updated `README.md`, `docs/reference.md`, and added `SECURITY.md` and `.github/dependabot.yml`. No new env vars (`VITE_SHOW_DEMO_CREDENTIALS` is optional for opt-in preview banners), no DB migrations. All gates green: 84 server + 27 SDK + 41 web tests, `ruff`, `pip check`, `tsc -b && vite build`, and headless Playwright desktop + mobile verification. Ready for Phase 2.
- **2026-12-03 — Phase 2 completed:** Added pure-ASGI `MaxBodySizeMiddleware` for `/v1/*` and `/api/datasets/*/import` + 1000-trace batch cap, hardened production `SECRET_KEY` validation (>= 32 chars) and `MultiFernet` HKDF/legacy/previous-key rotation, offloaded Argon2id to threads with 409 register race handling, eliminated ReDoS with `google-re2` (+ 1024-char pattern cap and capped/offloaded `similarity`), bounded `RateLimiter` with LRU/expiry eviction, rate-limited `/api/share*` with optional `AUTH_TRUSTED_PROXY_SECRET`, and added production JSON logging + `X-Request-ID` + bounded 15s shutdown + `/readyz` inline worker liveness check. Fixed concurrent `ingest_batch` races (`ON CONFLICT DO NOTHING` + Postgres `FOR UPDATE`), eliminated full-trace JSONB span reload in favor of incoming-`span_id` query + single SQL aggregate query, upgraded `next_cursor` to opaque base64 `(started_at, id)` with legacy ISO `before` support and `LIKE` wildcard escaping, pushed `project_stats` and `score_summary` aggregations into PostgreSQL SQL (retaining SQLite Python path), and switched dataset export to streaming JSONL with `Content-Disposition`. Optimized SSE session checks with 5s TTL cache + logout/delete invalidation hooks + per-user stream cap (default 20), unified `ModelPrice` overrides across ingest/replay/experiment/judge, added shared pooled `httpx.AsyncClient` + OpenAI 429/5xx/timeout retries, hardened judge prompt truncation/XML escaping, ran evaluators concurrently (`Semaphore(4)`), hardened `run_experiment`/`compare_experiments`/`put_*` upserts, and upgraded background worker (5m stale requeue + 14d job pruning + race-free generation wakeup) and retention (expired sessions + expired/revoked shares). Fixed all 4 SDK `BatchExporter` bugs (<=1000 chunking, 429/`Retry-After` retries, per-call `_FlushRequest` non-deadlocking flush, `atexit.unregister`), added implicit-only trace close, `AgentTracer` context manager, `async_experiment()`, `ui_base_url`, and PEP 561 `py.typed`. Hardened `web/vercel.json` (CSP with exact inline theme script SHA-256 hash), `web/nginx.conf` (`/assets/` security headers + port 8080), unprivileged `web/Dockerfile`, `server/Dockerfile` `/readyz` healthcheck, `docker-compose.yml`, and CI (`pytest-cov >= 75%` with greenlet concurrency + Playwright E2E job via `scripts/e2e_smoke.py`). Added `google-re2>=1.1` (regenerated `server/requirements.lock`) and `pytest-cov>=5` (dev). Optional new env vars: `SECRET_KEY_PREVIOUS`, `AUTH_TRUSTED_PROXY_SECRET`, `SHARE_RATE_LIMIT_REQUESTS`, `SHARE_RATE_LIMIT_WINDOW_SECONDS`, `MAX_SSE_STREAMS_PER_USER`, `AGENT_TRACER_UI_URL`. No DB migrations. Gotcha for Phase 3+: `server/pyproject.toml` sets `[tool.coverage.run] concurrency = ["greenlet", "thread"]` so async SQLAlchemy coverage stays accurate under Python 3.12; keep `web/vercel.json` CSP script hash synced if `web/index.html` inline theme script ever changes. All gates green: 103 server (83.62% cov) + 35 SDK + 41 web tests, `ruff`, `pip check`, `tsc -b && vite build`, and headless Playwright desktop + mobile smoke check. Ready for Phase 3.
- **2026-12-03 — Phase 3 completed:** Added client-side PII/secret redaction (`sdk/src/agent_tracer/redact.py`, `AgentTracer(redact=...)`) and zero-roundtrip `safe_json` fast path, sync/async generator streaming with automatic TTFT in `@tracer.observe`, and lazy zero-hard-dep idempotent auto-instrumentors (`instrument_openai`, `instrument_anthropic`, `instrument_google_genai`, `AgentTracerCallbackHandler`, `instrument_mcp_tool`) with `.uninstrument()`. Upgraded `POST /v1/traces` with bounded gzip decompression (zip-bomb protection <= `max_ingest_body_bytes`), binary OTLP Protobuf (`application/x-protobuf`) decoding/encoding (`opentelemetry-proto>=1.25`, `protobuf>=4.25`; regenerated `server/requirements.lock`), strict hex validation for trace/span/parent IDs, OTel GenAI semantic convention mapping (`gen_ai.operation.name`, `gen_ai.usage.cache_*`, `gen_ai.system`), and `resource.attributes` → synthesized `TraceIn` (`release`, `environment`, `metadata`). Added SDK-authenticated `GET /v1/experiments/compare` (registered before `/v1/experiments/{experiment_id}`), `agent-tracer eval` CLI (`sdk/src/agent_tracer/cli.py`), and reusable composite GitHub Action (`.github/actions/eval-gate/action.yml`). Built zero-dependency TypeScript SDK (`sdk-ts/`, `@agent-tracer/sdk`, dual ESM + CJS, Web Crypto IDs, dynamic Node `AsyncLocalStorage` with browser/Edge fallback, redaction, `BatchExporter`, datasets/experiments, and OpenAI/Anthropic wrappers), wired `sdk-ts` into `.github/workflows/ci.yml`, updated `docs/reference.md`, and upgraded `Settings.tsx` quickstart into Python / TypeScript / OpenTelemetry tabs (verified in `scripts/e2e_smoke.py`). No new env vars, no DB migrations. Gotcha for Phase 4: `sdk-ts` uses `npm ci` in CI so keep `sdk-ts/package-lock.json` committed and synced if `sdk-ts/package.json` changes; OTLP protobuf `MessageToDict` base64-encodes `bytes` IDs, normalized to lowercase hex in `decode_otlp_protobuf`. All gates green: 107 server (83.88% cov) + 54 Python SDK + 11 TS SDK + 41 web tests, `ruff`, `pip check`, `sdk-ts` ESM/CJS build, `web` build, and headless Playwright desktop + mobile verification. Ready for Phase 4.
