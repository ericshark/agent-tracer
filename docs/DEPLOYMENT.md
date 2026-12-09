# Agent Tracer deployment

- Dashboard: https://agent-tracer.ericzwierzynski.dev
- API readiness: https://agent-tracer-api.onrender.com/readyz
- Database: Supabase project `agent-tracer-prod` (`msfbgfymavjjbzndfhqf`).

Vercel builds `web/` from GitHub `main`. For the browser-session release,
`web/vercel.json` proxies browser API and streaming requests to Render from the
dashboard origin. The SDK continues to use the Render URL with a project key.
Set each exact dashboard origin in Render's `CORS_ORIGINS`. Render uses the
Supabase TLS session pooler and stores `DATABASE_URL`, `SECRET_KEY`,
and the CA file referenced by `PGSSLROOTCERT`. PostgREST exposes an empty schema.

Check GitHub Actions and the provider deployment logs after pushing. For
schema changes, review and apply Alembic separately before releasing code
that depends on the schema. Roll back code in the provider dashboards only
after checking database compatibility. Free Render can sleep when idle.

The dashboard domain uses a DNS-only Cloudflare CNAME to the project-specific
Vercel DNS target. The old Vercel address remains available. The API remains at
its existing Render hostname; no API domain was changed. Render `CORS_ORIGINS` includes both
`https://agent-tracer.ericzwierzynski.dev` and the old Vercel origin. Domain HTTPS
and desktop/mobile browser loading were verified on November 16, 2026.
The CORS update deploys through Render; verify `/readyz` and an OPTIONS request
with the new dashboard Origin header after deployment. Authenticated user flows
were not tested during the domain change.

## Background jobs and evals

Experiments run as database-backed jobs executed by a worker inside the API
process (`WORKER_MODE=inline`, the default), so no extra service is needed on
Render Free. Judge and replay calls use per-project provider keys stored under
Settings; without one the built-in simulator runs. Migrations are applied by hand
before releasing code that needs them: the evals release added
`0125979a5867`, `d643b3c0f62e`, `35d122a88892` and `87e42d38c899`, applied to
production on November 17, 2026 before the code deployed.

The alert worker starts evaluating rules when the API process starts and checks
again every minute while it runs. Render Free spins down after 15 minutes
without inbound traffic. Alert evaluation stops while the service sleeps and
uses each rule's current lookback window after wake-up. Use a continuously
running worker before depending on time-sensitive delivery.
[Render idle behavior](https://render.com/docs/free#spinning-down-on-idle)

Supabase Free requires a separate export for backup and recovery. Follow the
[Supabase backup guide](https://supabase.com/docs/guides/platform/backups) to
export the app schema and data to an approved storage location. Rehearse the
restore on an isolated PostgreSQL instance. Verify the Alembic revision, trace
and span counts, and span search before treating the backup as usable.

## Browser session and privacy rollout

Coordinate the Vercel and Render release. Review and apply Alembic revision
`9c6d0139c8ef` before deploying app code that requires it. This backfills legacy
share expiration and creates the browser session table. The backfill remains
in place after downgrading. Existing browsers must sign in again. New share
links put their credential in the browser fragment and submit it in a JSON body.
Legacy path links are supported until expiration. Keep access logs disabled on
Render and verify proxy logs and header forwarding before enabling the release.
Verify an account sign-in, sign-out, sanitized share, and live subscription
through the public dashboard origin. Remove the obsolete `VITE_API_BASE_URL`
setting after the coordinated deployment.

Keep `TRACE_RETENTION_ENABLED_AT` unset until separately authorized. On
activation set it to the actual UTC activation time in RFC 3339. The daily
cleanup starts once 30 days have passed, then removes traces older than 30 days,
along with their spans, shares, and trace-linked results. Dataset copies retain
their own lifecycle. Password-confirmed account deletion removes owned
workspaces where the account is the only member. In a shared workspace, assign
another owner in Team before deleting the last owner's account. Projects tied to
the departing account transfer to a remaining owner.

The Render service must install `requirements.lock` with hash verification before
installing the app with `--no-deps`. Match the reviewed Render Blueprint build and
start commands in existing dashboard configuration. Custom provider hosts must
be trusted by the operator, reviewed for DNS and network egress, and explicitly
listed in `OPENAI_PROVIDER_HOSTS`, `ANTHROPIC_PROVIDER_HOSTS`, or
`GEMINI_PROVIDER_HOSTS`. The official provider endpoints work with none of these
settings configured. Keep `PUBLIC_API_DOCS` unset unless interactive documentation
is intended to be public.

## Phase 4 platform rollout (migrations required before deploy)

Review and apply the three Phase 4 Alembic revisions to production Supabase
**before** deploying Phase 4 app code to Render and Vercel:

1. `a1b2c3d4e501` (`online_evals_and_alerts`): creates `online_eval_rules`,
   `alert_rules`, and `alert_events` with PostgreSQL Row Level Security enabled.
2. `a1b2c3d4e502` (`span_fts_and_saved_views`): creates `saved_views` (with
   PostgreSQL RLS) and adds the stored generated `search_vector` `tsvector`
   column plus GIN index `ix_spans_search_vector` on `spans` (indexing `name`,
   `model`, `error_message`, and bounded `left(input #>> '{}', 8192)` /
   `left(output #>> '{}', 8192)`). Adding a stored generated column rewrites the
   `spans` table on PostgreSQL; run during a low-traffic window on large databases.
3. `a1b2c3d4e503` (`orgs_rbac_and_audit_log`): creates `organizations`,
   `organization_members`, `organization_invites`, and `audit_logs` (all with
   PostgreSQL RLS), adds `projects.organization_id`, backfills a personal
   `Organization` (`owner` role) for every existing `User` and links all existing
   `Project` rows to their owner's workspace, then enforces `NOT NULL` + FK
   constraint on `projects.organization_id`.

Migration command (run from `server/` against the production session-pooler URL
with `PGSSLROOTCERT` configured):

```bash
alembic upgrade head
```

Post-migration verification checklist:
- Confirm `alembic current` reports `a1b2c3d4e503 (head)`.
- Confirm every existing user has an `owner` row in `organization_members` and
  zero rows in `projects` have `organization_id IS NULL`.
- Confirm RLS is enabled on all new tables (`online_eval_rules`, `alert_rules`,
  `alert_events`, `saved_views`, `organizations`, `organization_members`,
  `organization_invites`, `audit_logs`).
- Optional env var: set `GEMINI_PROVIDER_HOSTS` only if routing Google Gemini
  calls through an operator-approved custom HTTPS proxy; leave unset to use
  `https://generativelanguage.googleapis.com`.
- After deploying Render + Vercel, verify `/readyz`, Sessions/Users, Playground,
  Global Span Search, Saved Views, Online Eval rules, Alert rules (HTTPS-only,
  SSRF-validated), and Team/Audit Log.

## Sign in with Google rollout

Review and apply Alembic revision `a1b2c3d4e504` (`google_oauth_users`) to
production Supabase **before** deploying the updated API to Render:

- Makes `users.password_hash` nullable for Google-only accounts.
- Adds unique indexed `users.google_sub` to bind verified Google identities.

Configure these environment variables on Render (`agent-tracer-api`) using the
Web OAuth client from Google Cloud project `agent-tracer-482913`:

- `GOOGLE_OAUTH_CLIENT_ID`: OAuth 2.0 Web Client ID
- `GOOGLE_OAUTH_CLIENT_SECRET`: OAuth 2.0 Web Client Secret
- `GOOGLE_OAUTH_REDIRECT_URI`: `https://agent-tracer.ericzwierzynski.dev/api/auth/google/callback`

When `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET` are unset,
`GET /api/auth/providers` returns `{"google": false}` and the login page hides
the Google sign-in button.
