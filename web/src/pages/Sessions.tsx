import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";

import { Layout } from "../components/Layout";
import { EmptyState, GhostButton, SearchInput, Spinner } from "../components/ui";
import { api } from "../lib/api";
import {
  formatCost,
  formatDuration,
  formatPercent,
  formatTimeAgo,
  formatTokens,
} from "../lib/format";

type TabMode = "sessions" | "users";
const PAGE_SIZE = 50;

export function SessionsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const initialTab: TabMode = searchParams.get("tab") === "users" ? "users" : "sessions";
  const [tab, setTab] = useState<TabMode>(initialTab);
  const [searchInput, setSearchInput] = useState(() => searchParams.get("q") ?? "");
  const [debouncedQ, setDebouncedQ] = useState(() => searchParams.get("q") ?? "");
  const [userFilter, setUserFilter] = useState(() => searchParams.get("user_id") ?? "");
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedQ(searchInput);
      setOffset(0);
    }, 250);
    return () => clearTimeout(timer);
  }, [searchInput]);

  const switchTab = (nextTab: TabMode) => {
    setTab(nextTab);
    setOffset(0);
    const next = new URLSearchParams(searchParams);
    if (nextTab === "users") next.set("tab", "users");
    else next.delete("tab");
    setSearchParams(next, { replace: true });
  };

  const sessions = useQuery({
    queryKey: ["sessions", projectId, debouncedQ, userFilter, offset],
    queryFn: () =>
      api.listSessions(projectId!, {
        q: debouncedQ.trim() || undefined,
        user_id: userFilter.trim() || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
    enabled: !!projectId && tab === "sessions",
  });

  const users = useQuery({
    queryKey: ["users-analytics", projectId, debouncedQ, offset],
    queryFn: () =>
      api.listUsersAnalytics(projectId!, {
        q: debouncedQ.trim() || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
    enabled: !!projectId && tab === "users",
  });

  const activeTotal = tab === "sessions" ? (sessions.data?.total ?? 0) : (users.data?.total ?? 0);
  const hasPrev = offset > 0;
  const hasNext = offset + PAGE_SIZE < activeTotal;

  return (
    <Layout title="Sessions & Users">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div
          role="tablist"
          aria-label="Analytics view"
          className="inline-flex items-center gap-1 rounded-lg border border-hairline bg-surface-1 p-1"
        >
          {(
            [
              ["sessions", "Sessions"],
              ["users", "Users"],
            ] as const
          ).map(([id, label]) => {
            const active = tab === id;
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => switchTab(id)}
                className={`mono rounded-md px-3 py-1 text-xs transition-colors ${
                  active
                    ? "bg-surface-2 text-ink ring-1 ring-hairline"
                    : "text-ink-muted hover:text-ink"
                }`}
              >
                {label}
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {tab === "sessions" && userFilter && (
            <span className="mono inline-flex items-center gap-1.5 rounded-md border border-accent/40 bg-accent-soft px-2 py-1 text-xs text-accent">
              user: {userFilter}
              <button
                type="button"
                aria-label="Clear user filter"
                onClick={() => {
                  setUserFilter("");
                  setOffset(0);
                }}
                className="hover:text-ink"
              >
                ×
              </button>
            </span>
          )}
          <SearchInput
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder={tab === "sessions" ? "Search sessions…" : "Search users…"}
            aria-label={tab === "sessions" ? "Search sessions" : "Search users"}
            className="w-full sm:w-64"
          />
        </div>
      </div>

      {tab === "sessions" ? (
        sessions.isLoading ? (
          <Spinner label="Loading sessions…" />
        ) : (sessions.data?.items.length ?? 0) === 0 ? (
          <EmptyState title="No sessions recorded">
            Pass <code className="mono">session_id</code> when starting traces to group multi-turn
            conversations into sessions.
          </EmptyState>
        ) : (
          <div className="card">
            <div className="overflow-x-auto rounded-[12px]">
              <table className="mono w-full min-w-[880px] text-[13px]">
                <thead>
                  <tr className="border-b border-hairline text-left text-xs text-ink-secondary">
                    <th className="px-5 py-2.5 font-medium">Session</th>
                    <th className="px-3 py-2.5 font-medium">User</th>
                    <th className="px-3 py-2.5 text-right font-medium">Turns</th>
                    <th className="px-3 py-2.5 font-medium">Health</th>
                    <th className="px-3 py-2.5 text-right font-medium">Duration</th>
                    <th className="px-3 py-2.5 text-right font-medium">Tokens</th>
                    <th className="px-3 py-2.5 text-right font-medium">Spend</th>
                    <th className="px-5 py-2.5 text-right font-medium">Last activity</th>
                  </tr>
                </thead>
                <tbody>
                  {sessions.data!.items.map((session) => (
                    <tr
                      key={session.session_id}
                      className="border-b border-hairline transition-colors last:border-0 hover:bg-surface-2/60"
                    >
                      <td className="px-5 py-2.5">
                        <Link
                          to={`/projects/${projectId}/sessions/${encodeURIComponent(session.session_id)}`}
                          className="block max-w-[240px] truncate text-ink hover:text-accent"
                        >
                          {session.session_id}
                        </Link>
                        <span className="block max-w-[240px] truncate text-[10.5px] text-ink-muted">
                          {session.latest_trace_name}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 text-xs text-ink-secondary">
                        {session.user_id ? (
                          <button
                            type="button"
                            onClick={() => {
                              setUserFilter(session.user_id ?? "");
                              setOffset(0);
                            }}
                            className="max-w-[160px] truncate hover:text-accent"
                          >
                            {session.user_id}
                          </button>
                        ) : (
                          <span className="text-ink-muted">—</span>
                        )}
                      </td>
                      <td className="px-3 py-2.5 text-right whitespace-nowrap tabular-nums text-ink">
                        {session.trace_count}
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap text-xs">
                        {session.error_count > 0 ? (
                          <span className="rounded border border-critical/40 bg-critical/10 px-1.5 py-0.5 text-[11px] text-critical">
                            {session.error_count} error{session.error_count === 1 ? "" : "s"}
                          </span>
                        ) : (
                          <span className="rounded border border-good/30 bg-good/10 px-1.5 py-0.5 text-[11px] text-good">
                            healthy
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2.5 text-right whitespace-nowrap tabular-nums text-ink-secondary">
                        {formatDuration(session.total_duration_ms)}
                      </td>
                      <td className="px-3 py-2.5 text-right whitespace-nowrap tabular-nums text-ink-secondary">
                        {formatTokens(session.total_input_tokens + session.total_output_tokens)}
                      </td>
                      <td className="px-3 py-2.5 text-right whitespace-nowrap tabular-nums text-ink">
                        {formatCost(session.total_cost_usd)}
                      </td>
                      <td
                        className="px-5 py-2.5 text-right whitespace-nowrap text-xs text-ink-muted"
                        title={new Date(session.last_started_at).toLocaleString()}
                      >
                        {formatTimeAgo(session.last_started_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )
      ) : users.isLoading ? (
        <Spinner label="Loading user analytics…" />
      ) : (users.data?.items.length ?? 0) === 0 ? (
        <EmptyState title="No user analytics yet">
          Pass <code className="mono">user_id</code> on your traces to track per-user spend,
          error rates, and session activity.
        </EmptyState>
      ) : (
        <div className="card">
          <div className="overflow-x-auto rounded-[12px]">
            <table className="mono w-full min-w-[820px] text-[13px]">
              <thead>
                <tr className="border-b border-hairline text-left text-xs text-ink-secondary">
                  <th className="px-5 py-2.5 font-medium">User</th>
                  <th className="px-3 py-2.5 text-right font-medium">Traces</th>
                  <th className="px-3 py-2.5 text-right font-medium">Sessions</th>
                  <th className="px-3 py-2.5 text-right font-medium">Error rate</th>
                  <th className="px-3 py-2.5 text-right font-medium">Tokens</th>
                  <th className="px-3 py-2.5 text-right font-medium">Spend</th>
                  <th className="px-5 py-2.5 text-right font-medium">Last seen</th>
                </tr>
              </thead>
              <tbody>
                {users.data!.items.map((u) => (
                  <tr
                    key={u.user_id}
                    className="border-b border-hairline transition-colors last:border-0 hover:bg-surface-2/60"
                  >
                    <td className="px-5 py-2.5">
                      <button
                        type="button"
                        onClick={() => {
                          setUserFilter(u.user_id);
                          switchTab("sessions");
                        }}
                        className="max-w-[260px] truncate text-ink hover:text-accent"
                      >
                        {u.user_id}
                      </button>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-ink">
                      {u.trace_count}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-ink-secondary">
                      {u.session_count}
                    </td>
                    <td className="px-3 py-2.5 text-right whitespace-nowrap tabular-nums">
                      <span className={u.error_count > 0 ? "text-critical" : "text-good"}>
                        {formatPercent(u.error_rate)}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-right whitespace-nowrap tabular-nums text-ink-secondary">
                      {formatTokens(u.total_tokens)}
                    </td>
                    <td className="px-3 py-2.5 text-right whitespace-nowrap tabular-nums text-ink">
                      {formatCost(u.total_cost_usd)}
                    </td>
                    <td
                      className="px-5 py-2.5 text-right whitespace-nowrap text-xs text-ink-muted"
                      title={new Date(u.last_seen_at).toLocaleString()}
                    >
                      {formatTimeAgo(u.last_seen_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {(hasPrev || hasNext) && (
        <div className="mt-4 flex items-center justify-between text-xs text-ink-muted">
          <span className="mono">
            Showing {offset + 1}–{Math.min(offset + PAGE_SIZE, activeTotal)} of {activeTotal}
          </span>
          <div className="flex gap-2">
            <GhostButton
              type="button"
              disabled={!hasPrev}
              onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
              className="!py-1 text-xs"
            >
              ← Previous
            </GhostButton>
            <GhostButton
              type="button"
              disabled={!hasNext}
              onClick={() => setOffset((o) => o + PAGE_SIZE)}
              className="!py-1 text-xs"
            >
              Next →
            </GhostButton>
          </div>
        </div>
      )}
    </Layout>
  );
}
