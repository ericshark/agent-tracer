# Phase 4 — Flagship Platform Capabilities

**Prerequisite:** Phase 3 completed (`[x]` in [README.md](README.md))  
**DB Migrations:** Yes — 3 reviewed Alembic migrations (all new PostgreSQL tables must enable Row Level Security matching `9c6d0139c8ef`)  
**Follow protocol in:** [README.md](README.md)

## Goal

Elevate Agent Tracer into a full agent engineering platform: Multi-Turn Sessions & User Analytics, Google Gemini + Multi-Model Replay & Prompt Playground, Online Evaluators & Real-Time Webhook Alerts, Full-Text Span Search & Saved Views, and Team Workspaces with RBAC & Audit Logging.

> **Production Migration Note:** Document every new Alembic revision in `docs/DEPLOYMENT.md` so production Supabase migrations are applied before deploying Phase 4 app code.

---

## Checklist

### 4.1 Multi-Turn Sessions & User Analytics *(No DB migration)*

- [x] **Backend session & user aggregation endpoints** (`server/app/api/sessions.py` [NEW], `server/app/schemas/sessions.py` [NEW], `server/app/main.py`):
  - `GET /api/projects/{project_id}/sessions`: SQL `GROUP BY session_id` (excluding experiment traces) returning `session_id`, `trace_count`, `error_count`, `first_started_at`, `last_started_at`, `total_duration_ms`, `total_input_tokens`, `total_output_tokens`, `total_cost_usd`, `user_id`, `latest_trace_name`, paginated (`limit`/`offset`) + searchable (`q`, `user_id`).
  - `GET /api/projects/{project_id}/sessions/{session_id}`: ordered chronological list of traces in the session with root span input/output preview, scores, and cumulative metrics.
  - `GET /api/projects/{project_id}/users`: per-`user_id` trace count, error rate, total tokens, total cost, and last seen timestamp.
- [x] **Frontend Sessions UI** (`web/src/pages/Sessions.tsx` [NEW], `web/src/pages/SessionDetail.tsx` [NEW], `web/src/App.tsx`, `web/src/components/Layout.tsx`, `web/src/components/TraceTable.tsx`, `web/src/pages/TraceDetail.tsx`, `web/src/lib/api.ts`, `web/src/lib/types.ts`):
  - Add **Sessions** nav item in `Layout.tsx` (with tab toggle for Sessions / Users analytics).
  - Build `SessionsPage` (table with turn count, error indicator, cumulative spend/tokens, last activity) and `SessionDetailPage` (multi-turn conversation timeline with expandable turn cards and deep links into each trace's waterfall).
  - Link `session_id` badges in `TraceTable` and `TraceDetail` directly to `/projects/:projectId/sessions/:sessionId`.

### 4.2 Google Gemini Provider, Multi-Model Replay & Prompt Playground *(No DB migration)*

- [x] **Add Google Gemini provider & refresh model pricing** (`server/app/config.py`, `server/app/core/provider_urls.py`, `server/app/core/llm.py`, `server/app/core/pricing.py`, `server/app/schemas/projects.py`, `server/app/schemas/replay.py`, `server/app/schemas/experiments.py`):
  - Add `"gemini"` (`https://generativelanguage.googleapis.com` + `gemini_provider_hosts: str = ""` allowlist) using direct `httpx.AsyncClient` REST calls (`v1beta/models/{model}:generateContent` with `x-goog-api-key` header, `follow_redirects=False, trust_env=False`, retry on `429`/`5xx`, structured JSON schema via `responseMimeType`/`responseSchema`, tool/function call extraction, and cached token accounting).
  - Update `infer_provider` for `gemini*` models and update `BUILTIN_PRICES` with Gemini (`gemini-2.5-pro`, `gemini-2.5-flash`, `gemini-2.5-flash-lite`), OpenAI (`gpt-5`, `gpt-4.1-nano`, `o4-mini`), and DeepSeek models.
  - Forward `temperature` cleanly on Anthropic when `top_p` is not also specified.
  - Add `POST /api/projects/{project_id}/playground/run` executing a single prompt across 1–3 selected models concurrently (reusing `app.core.llm.complete`, zero tool execution, zero DB mutation unless saved).
- [x] **Multi-model Replay & Playground UI** (`web/src/components/ReplayPanel.tsx`, `web/src/pages/Playground.tsx` [NEW], `web/src/pages/Settings.tsx`, `web/src/pages/Experiments.tsx`, `web/src/App.tsx`, `web/src/components/Layout.tsx`):
  - Add Gemini to provider dropdowns in `Settings.tsx` and `ReplayPanel.tsx`.
  - Add **Side-by-Side Compare** mode in `ReplayPanel` (run 2–3 models against the same span messages and view latency, tokens, cost, and output side by side) + **"Promote to Experiment"** button pre-filling `NewExperimentModal`.
  - Add standalone **Playground** page (`/projects/:projectId/playground`) with system prompt, message list, `{{variable}}` substitution, multi-model parallel run, and "Save as Experiment".

### 4.3 Online Evaluators & Real-Time Alerts *(Alembic Migration A)*

- [x] **Database models & Alembic Migration A** (`server/app/models.py`, `server/alembic/versions/a1b2c3d4e501_online_evals_and_alerts.py` [NEW]):
  - `OnlineEvalRule`: `project_id`, `evaluator_id` (FK `evaluators.id` ON DELETE CASCADE), `enabled` (bool), `sample_rate` (float `0.0–1.0`), `filter_name` (nullable str), `filter_environment` (nullable str), `filter_status` (nullable str).
  - `AlertRule`: `project_id`, `name`, `enabled`, `metric` (`error_rate` | `p95_latency_ms` | `cost_usd` | `score_mean`), `score_name` (nullable str), `comparator` (`gt` | `lt`), `threshold` (float), `window_minutes` (int), `cooldown_minutes` (int), `webhook_url` (str 512), `webhook_secret_encrypted` (nullable Text), `last_triggered_at` (nullable DateTime).
  - `AlertEvent`: `alert_rule_id` (FK ON DELETE CASCADE), `project_id`, `triggered_at`, `metric_value`, `threshold`, `status` (`sent` | `failed`), `error` (nullable Text).
  - Enable PostgreSQL RLS on all three tables in `upgrade()`.
- [x] **Online eval runner & SSRF-safe webhook alerting engine** (`server/app/core/online_evals.py` [NEW], `server/app/core/alerts.py` [NEW], `server/app/api/alerts.py` [NEW], `server/app/core/ingest.py`, `server/app/core/handlers.py`, `server/app/core/jobs.py`, `server/app/main.py`):
  - On trace transition to completed (`ok`/`error`, non-experiment) in `ingest_batch`, enqueue `online_eval.run` job (`dedupe_key=f"online_eval:{trace.id}:{rule.id}"`) using deterministic SHA-256 hash sampling on `trace.trace_id` against `rule.sample_rate`.
  - Implement strict webhook URL SSRF validator in `alerts.py`: HTTPS only, resolve DNS via `socket.getaddrinfo`, reject loopback / private / link-local / multicast / reserved / unspecified IPv4 & IPv6 addresses before connecting, `follow_redirects=False, trust_env=False`, timeout `10s`, optional `X-Agent-Tracer-Signature` HMAC-SHA256 header.
  - Evaluate enabled `AlertRule`s periodically inside the worker loop (every 60s), respecting `cooldown_minutes`, recording `AlertEvent` rows.
  - Expose CRUD + `POST /api/alerts/{rule_id}/test` + `GET /api/projects/{project_id}/alert-events` and `OnlineEvalRule` CRUD endpoints.
- [x] **Online Evals & Alerts UI** (`web/src/pages/Evaluators.tsx`, `web/src/pages/Settings.tsx`):
  - Add "Auto-run on live traces" toggle + sample rate + optional trace-name/environment filter per evaluator in `Evaluators.tsx`.
  - Add **Alerts** section in `Settings.tsx` (create/toggle/delete alert rules, test webhook delivery, view recent alert events).

### 4.4 Full-Text Span Search & Saved Views *(Alembic Migration B)*

- [x] **Database migration B & Search/Views API** (`server/app/models.py`, `server/alembic/versions/a1b2c3d4e502_span_fts_and_saved_views.py` [NEW], `server/app/api/search.py` [NEW], `server/app/main.py`):
  - Add `SavedView` model (`project_id`, `created_by`, `name`, `filters` JSONVariant, `created_at`) with PostgreSQL RLS.
  - On PostgreSQL in `upgrade()`: add generated `search_vector` `tsvector` column + GIN index on `spans` indexing `name`, `model`, `error_message`, and bounded `left(input::text, 8192)` / `left(output::text, 8192)`.
  - Implement `GET /api/projects/{project_id}/search?q=...&kind=...&status=...&limit=50` using `websearch_to_tsquery` + `ts_headline` on PostgreSQL and escaped `ILIKE` fallback on SQLite.
  - Implement `GET/POST/DELETE /api/projects/{project_id}/views`.
- [x] **Global Span Search & Saved Views UI** (`web/src/components/Layout.tsx`, `web/src/pages/ProjectOverview.tsx`, `web/src/lib/api.ts`):
  - Upgrade TopBar search to support switching between trace search and full-text span content search (with result snippets jumping straight to `/projects/:projectId/traces/:tracePk?span=:spanId`).
  - Add Saved Views bar in `ProjectOverview` (save current filter combination as a named pill, click to apply, delete saved views).

### 4.5 Team Workspaces, RBAC & Audit Trail *(Alembic Migration C)*

- [x] **Database models & Alembic Migration C** (`server/app/models.py`, `server/alembic/versions/a1b2c3d4e503_orgs_rbac_and_audit_log.py` [NEW]):
  - Add `Organization` (`id`, `name`, `slug` unique, `created_at`).
  - Add `OrganizationMember` (`organization_id`, `user_id`, `role` in `owner | admin | member | viewer`, unique `(organization_id, user_id)`).
  - Add `OrganizationInvite` (`organization_id`, `email`, `role`, `token_hash` unique, `invited_by`, `expires_at`, `accepted_at`).
  - Add `AuditLog` (`organization_id`, `project_id` nullable, `actor_id` nullable FK SET NULL, `action`, `resource_type`, `resource_id`, `metadata` JSONVariant, `created_at`).
  - Add nullable `Project.organization_id` FK (`organizations.id` ON DELETE CASCADE); data migration creates a personal `Organization` for every existing `User` (role `owner`) and assigns all existing `Project` rows to their owner's organization, then makes `organization_id` `NOT NULL`. Enable PostgreSQL RLS on all new tables.
- [x] **Evolve authorization & audit logging** (`server/app/api/access.py`, `server/app/api/deps.py`, `server/app/core/audit.py` [NEW], `server/app/api/orgs.py` [NEW], `server/app/api/auth.py`, `server/app/api/projects.py`, `server/app/api/shares.py`, `server/app/api/alerts.py`, `server/app/main.py`):
  - Auto-create a personal `Organization` + `owner` membership on `POST /api/auth/register`.
  - Update `can_access(user, min_role="viewer")` and `get_owned_project` / `require_project_role(min_role)` so:
    - `viewer`: read-only access (traces, stats, sessions, search, datasets, experiments, comparisons).
    - `member`: annotations/scores, dataset capture/edit, replays, playground, evaluators, experiments, shares.
    - `admin` / `owner`: API keys, provider credentials, model prices, score configs, alert rules, online eval rules, project settings/delete, org invites & member roles.
  - Record immutable `AuditLog` entries on API key create/revoke, credential put/delete, share create/revoke, alert rule create/delete, project delete, and org invite/role change/removal.
  - Expose org/member/invite/audit-log endpoints (`/api/orgs`, `/api/orgs/{id}/members`, `/api/orgs/{id}/invites`, `/api/invites/accept`, `/api/orgs/{id}/audit-logs`).
- [x] **Team & Audit Log UI** (`web/src/pages/Team.tsx` [NEW], `web/src/App.tsx`, `web/src/components/Layout.tsx`, `web/src/pages/Projects.tsx`):
  - Add **Team** page (member list, role selector for admins/owners, copyable invite links, filterable Audit Log table) and hide/disable admin-only controls in the UI for `viewer`/`member` roles.
- [x] **Update `docs/DEPLOYMENT.md` & `docs/reference.md`** documenting the 3 Phase 4 Alembic migrations, `GEMINI_PROVIDER_HOSTS`, Online Evals, Alerts, Sessions, Playground, FTS, and Team Workspaces.

---

## Phase 4 Completion Criteria

- Every checkbox above is `[x]`.
- Alembic `upgrade head → downgrade base → upgrade head` succeeds cleanly (verify migration data backfill with existing users/projects).
- New tests passing:
  - `server/tests/test_sessions.py`
  - `server/tests/test_gemini.py` (mocked Gemini REST + playground)
  - `server/tests/test_online_evals_alerts.py` (deterministic sampling, cooldown, HMAC signature, SSRF private-IP rejection)
  - `server/tests/test_search_views.py`
  - `server/tests/test_rbac_audit.py` (role enforcement matrix: `viewer` vs `member` vs `admin` vs cross-org isolation + audit log assertions)
- All standard verification gates in [README.md](README.md) pass (`pytest` server + SDK, `ruff`, `pip check`, `web` test + build, `sdk-ts` test + build).
- Headless Playwright verification confirms Sessions, Playground, Multi-Model Replay, Online Eval toggles, Alerts UI, Global Span Search + Saved Views, and Team/Audit Log UI work with 0 console/page errors and 0 horizontal overflow on desktop & mobile.
- Temporary processes terminated, ports verified free, `docs/roadmap/README.md` updated (all 4 phases `[x]`), and Phase 4 committed cleanly.
