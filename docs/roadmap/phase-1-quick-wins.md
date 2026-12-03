# Phase 1 — Quick Wins, Bug Fixes, Accessibility & Built-In UI Unlocks

**Prerequisite:** None (baseline `5b3d2cf`)  
**DB Migrations:** None  
**Follow protocol in:** [README.md](README.md)

## Goal

Fix every verified UI/UX bug from the audit, eliminate the production demo-credential leak on the landing page, wire already-implemented backend endpoints into the React dashboard, address WCAG 2.2 AA accessibility gaps, and update outdated repository docs/hygiene.

---

## Checklist

### 1.1 Critical Web Bug Fixes & Visual Polish

- [ ] **Hide dev demo credentials on production landing page** (`web/src/pages/Landing.tsx:108, 177-181`): Replace `const showDemo = !import.meta.env.VITE_API_BASE_URL;` with `const showDemo = import.meta.env.DEV || import.meta.env.VITE_SHOW_DEMO_CREDENTIALS === "true";` (matching `Login.tsx`).
- [ ] **Fix landing hero pill `.live-dot` & feature cards** (`web/src/pages/Landing.tsx:37-83, 152, 303`): Add `h-1.5 w-1.5 rounded-full bg-accent` to the hero `.live-dot` span; add **Datasets**, **Evaluators** (deterministic, trajectory, LLM-as-judge), and **Experiments** to `FEATURES`; keep SDK install snippet consistent (`pip install -e sdk` across Landing, Settings, and Onboarding until published to PyPI).
- [ ] **Add React `ErrorBoundary` & 404 route** (`web/src/components/ErrorBoundary.tsx` [NEW], `web/src/App.tsx`): Wrap `<Suspense>` and `<Routes>` in an `ErrorBoundary` showing a clean recovery card (reload / return home) for runtime or stale lazy-chunk errors; replace wildcard `<Navigate to="/" replace />` with a clean 404 view.
- [ ] **Fix `ReplayPanel` stale form state across spans** (`web/src/components/SpanInspector.tsx:179`): Pass `key={span.id}` to `<ReplayPanel key={span.id} span={span} projectId={projectId} />`.
- [ ] **Fix `SpanInspector` active tab styling & inline evaluate action** (`web/src/components/SpanInspector.tsx:86-105, 177`): Add `border-b-2` to tab buttons, resolve `text-ink` vs `text-critical` class conflict so the active tab underline renders cleanly, and add a "Run evaluators" modal/action on the Scores tab calling `api.evaluateTrace`.
- [ ] **Render `tool_calls` in `JsonView` / `MessageBubble`** (`web/src/components/JsonView.tsx:31-80, 102-108`): Extend `MessageLike` to include optional `tool_calls` (supporting both Anthropic `{id, name, input}` and OpenAI `{id, function: {name, arguments}}` shapes) and render structured tool-call blocks inside `MessageBubble` so tool-only assistant replies are never blank.
- [ ] **Fix `TraceDetail` error state, span reset, and trace delete** (`web/src/pages/TraceDetail.tsx:47-74`): Render `<EmptyState>` + back link when `trace.isError` instead of infinite `<Spinner>`; reset `selectedSpanId` to `null` when `tracePk` changes; add a **Delete** button with confirmation modal calling `api.deleteTrace(tracePk)` and navigating back to `/projects/${projectId}`.
- [ ] **Fix `TracesChart` fractional Y-axis ticks & `TraceTable` column wrapping** (`web/src/components/TracesChart.tsx:31-38, 120`, `web/src/components/TraceTable.tsx:98-118`): Adjust `niceMax(n)` so small maxima are even integers (`2, 4, 6`) avoiding `1.5` ticks; add `whitespace-nowrap` to `Spans` and `Started` cells.
- [ ] **Add SVG favicon** (`web/public/favicon.svg` [NEW], `web/index.html`): Add a crisp SVG favicon matching `LogoMark` and link it in `index.html`.
- [ ] **Harden SSE client** (`web/src/lib/sse.ts:26-60`): Stop reconnecting on terminal `403`/`404` responses (only retry on network errors / `5xx`), and concatenate multi-line `data:` lines per EventSource spec.

### 1.2 Surface Already-Built Backend Endpoints in the UI

- [ ] **Extend API client & TypeScript types** (`web/src/lib/types.ts`, `web/src/lib/api.ts`):
  - Add `ModelPrice` + `listModelPrices`, `putModelPrice`, `deleteModelPrice`
  - Add `ScoreConfig` + `listScoreConfigs`, `putScoreConfig`, `deleteScoreConfig`
  - Extend `createApiKey(projectId, name, scopes?: ApiKeyScope[])`
  - Add `updateProject`, `updateDataset`, `updateEvaluator`, `dryRunEvaluator`
  - Extend `listTraces` query params: `user_id`, `environment`, `score_name`, `score_min`, `score_max`, `before`
  - Add `offset`/`limit` params to `listExperimentItems`
- [ ] **Upgrade `Settings` page** (`web/src/pages/Settings.tsx`, `web/src/components/Scores.tsx`):
  - Display error banners for every mutation (`create`/`revoke` API key, `save`/`remove` credentials, project update/delete, price & score-config CRUD).
  - Add confirmation modals before revoking an API key, deleting a credential, or deleting a project.
  - Add **API Key Scopes** checkboxes (`ingest`, `read`, `write`, all checked by default) and render scope chips on each key.
  - Add **Model Price Overrides** CRUD section (`model_prefix`, `input_per_mtok`, `output_per_mtok`, `cache_read_per_mtok`, `cache_write_per_mtok`).
  - Add **Score Configs** CRUD section (`name`, `data_type`, `min_value`/`max_value` or `categories`, `description`) and update `ScoresPanel` (`web/src/components/Scores.tsx`) to render typed controls (dropdown for configured categorical scores, min/max validated input for numeric scores).
  - Add **Project settings** section (rename / edit description / delete project).
  - Replace hardcoded `http://localhost:8000` in quickstart snippets with `window.location.origin` (noting API base URL if hosted separately), and update credentials description to mention Replay, LLM Judges, and Prompt Experiments.
- [ ] **Upgrade `Evaluators` page** (`web/src/pages/Evaluators.tsx`):
  - Add **Edit** button on saved evaluators calling `PATCH /api/evaluators/{id}`.
  - Add **Dry Run** panel inside the create/edit modal to pick a recent trace (and optional expected output) and test via `POST /api/projects/{id}/evaluators/dry-run` before saving.
- [ ] **Upgrade `ProjectOverview` & `ExperimentDetail` filtering & pagination** (`web/src/pages/ProjectOverview.tsx`, `web/src/pages/ExperimentDetail.tsx`):
  - Debounce trace search (`250ms`).
  - Add filter controls for `environment` (including `experiment`), `user_id`, and `score_name` / `score_min` / `score_max`.
  - Add keyset "Load more" pagination (`useInfiniteQuery` using `next_cursor`) so projects with >50 traces can browse all traces.
  - Render explicit error states when `stats.isError` or `traces.isError` instead of falling back to `OnboardingEmptyState`.
  - Add pagination controls in `ExperimentDetail` when `total > limit`.

### 1.3 Accessibility (WCAG 2.2 AA)

- [ ] **Fix `Waterfall` nested interactive elements & keyboard tree navigation** (`web/src/components/Waterfall.tsx`): Replace `<button>` wrapping `<span role="button">` with a valid `role="tree"` / `role="treeitem"` row layout where expand/collapse is a sibling `<button>`; support `ArrowDown`/`ArrowUp` (move selection), `ArrowLeft` (collapse or jump to parent), and `ArrowRight` (expand or jump to first child).
- [ ] **Upgrade `Modal`, `Menu`, `CopyButton`, and color contrast** (`web/src/components/ui.tsx`, `web/src/index.css`):
  - Add focus trap, initial focus on open, and focus restoration to trigger on close in `Modal`.
  - Add `ArrowDown`/`ArrowUp`/`Home`/`End` keyboard navigation in `Menu`.
  - Handle clipboard rejection cleanly in `CopyButton` (`.catch(() => {})` with non-throwing fallback).
  - Raise `--text-muted` contrast to WCAG AA ≥4.5:1 (`#8b9288` on dark `#1c1f1c`, `#5e645c` on light `#fbfbf9`) and add visible `:focus-visible` outlines.

### 1.4 Documentation & Repo Hygiene

- [ ] **Fix docs & add security/dependency hygiene files**:
  - Fix port mismatch in `README.md` (`WEB_PORT=3001` vs `localhost:3000`).
  - Update `docs/reference.md` share-link docs (fragment URL `/share#<token>`, aggregate-only metrics, mandatory expiry).
  - Add `SECURITY.md` with vulnerability disclosure instructions.
  - Add `.github/dependabot.yml` covering `pip` (`/server`, `/sdk`), `npm` (`/web`), `github-actions`, and `docker`.

---

## Phase 1 Completion Criteria

- Every checkbox above is `[x]`.
- New Vitest unit/component tests cover: `JsonView` `tool_calls`, `TracesChart` integer ticks, `ErrorBoundary`, `Waterfall` keyboard tree, and `Landing` demo-banner gating.
- All standard checks in [README.md](README.md) pass (`pytest` server + SDK, `ruff`, `web` test + build).
- Headless Playwright verification on production `vite preview` + seeded API confirms:
  - Production landing page does **not** render `demo@agenttracer.dev`; hero pill dot is visible.
  - `SpanInspector` shows active tab underline and renders `tool_calls`.
  - `Settings` shows API key scopes, Model Prices, Score Configs, and displays an error banner on rejected provider URL.
  - `Evaluators` Dry Run succeeds on a seeded trace.
  - `Overview` trace pagination & filters work; desktop (`1440×900`) and mobile (`390×844`) have 0 console/page errors and 0 horizontal overflow.
- Temporary processes terminated, ports verified free, `docs/roadmap/README.md` updated, and Phase 1 committed cleanly.
