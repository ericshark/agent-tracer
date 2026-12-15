import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { AgentBreakdown } from "../components/AgentBreakdown";
import {
  ActivityIcon,
  BookmarkIcon,
  CheckCircleIcon,
  ChevronDownIcon,
  ClockIcon,
  CoinIcon,
  FilterIcon,
} from "../components/icons";
import { Layout } from "../components/Layout";
import { QualityCard } from "../components/QualityCard";
import { KpiStrip, StatTile, type StatDelta } from "../components/StatTile";
import { TraceTable } from "../components/TraceTable";
import { TracesChart } from "../components/TracesChart";
import {
  EmptyState,
  GhostButton,
  Menu,
  MenuItem,
  PrimaryButton,
  Spinner,
  TextInput,
} from "../components/ui";
import { api } from "../lib/api";
import {
  formatCost,
  formatCount,
  formatDuration,
  formatPercent,
  formatTokens,
} from "../lib/format";
import { subscribeLive } from "../lib/sse";
import { windowDeltas } from "../lib/stats";
import { canEditRole, type SavedView, type TraceSummary } from "../lib/types";

const WINDOWS = [
  { hours: 24, label: "24h" },
  { hours: 24 * 7, label: "7d" },
  { hours: 24 * 30, label: "30d" },
];

const STATUS_FILTERS = [
  ["", "All statuses"],
  ["ok", "OK"],
  ["error", "Errors"],
  ["running", "Running"],
] as const;

const ENV_PRESETS = [
  ["", "Default (non-experiment)"],
  ["production", "production"],
  ["staging", "staging"],
  ["development", "development"],
  ["experiment", "experiment"],
] as const;

const TRACE_PAGE_SIZE = 50;

/** Relative change as a delta chip; `higherIsBetter` decides its color. */
function relativeDelta(change: number | null, higherIsBetter: boolean): StatDelta | null {
  if (change === null || Math.abs(change) < 0.001) return null;
  const up = change > 0;
  return {
    text: formatPercent(Math.abs(change)),
    direction: up ? "up" : "down",
    good: up === higherIsBetter,
  };
}

export function ProjectOverviewPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const urlSearch = params.get("q") ?? "";
  const [searchInput, setSearchInput] = useState(urlSearch);
  const [debouncedSearch, setDebouncedSearch] = useState(urlSearch);
  const [statusFilter, setStatusFilter] = useState("");
  const [environment, setEnvironment] = useState(() => params.get("environment") ?? "");
  const [userId, setUserId] = useState(() => params.get("user_id") ?? "");
  const [promptRevision, setPromptRevision] = useState(() => params.get("prompt_revision") ?? "");
  const [scoreName, setScoreName] = useState(() => params.get("score_name") ?? "");
  const [scoreMin, setScoreMin] = useState(() => params.get("score_min") ?? "");
  const [scoreMax, setScoreMax] = useState(() => params.get("score_max") ?? "");
  const [showFilters, setShowFilters] = useState(
    () =>
      Boolean(
        params.get("environment") ||
          params.get("user_id") ||
          params.get("prompt_revision") ||
          params.get("score_name") ||
          params.get("score_min") ||
          params.get("score_max"),
      ),
  );
  const [hours, setHours] = useState(24);
  const [live, setLive] = useState(false);
  const [compareBase, setCompareBase] = useState<string | null>(null);
  const [savingView, setSavingView] = useState(false);
  const [viewName, setViewName] = useState("");
  const tableRef = useRef<HTMLDivElement>(null);

  const projects = useQuery({ queryKey: ["projects"], queryFn: api.listProjects });
  const currentProject = projects.data?.find((p) => p.id === projectId);
  const canSaveViews = canEditRole(currentProject?.my_role);

  const savedViews = useQuery({
    queryKey: ["saved-views", projectId],
    queryFn: () => api.listSavedViews(projectId!),
    enabled: !!projectId,
  });

  const createView = useMutation({
    mutationFn: () => {
      const filters: Record<string, string> = {};
      if (debouncedSearch.trim()) filters.q = debouncedSearch.trim();
      if (statusFilter) filters.status = statusFilter;
      if (environment.trim()) filters.environment = environment.trim();
      if (userId.trim()) filters.user_id = userId.trim();
      if (promptRevision.trim()) filters.prompt_revision = promptRevision.trim();
      if (scoreName.trim()) filters.score_name = scoreName.trim();
      if (scoreMin.trim()) filters.score_min = scoreMin.trim();
      if (scoreMax.trim()) filters.score_max = scoreMax.trim();
      return api.createSavedView(projectId!, { name: viewName.trim(), filters });
    },
    onSuccess: () => {
      setViewName("");
      setSavingView(false);
      void queryClient.invalidateQueries({ queryKey: ["saved-views", projectId] });
    },
  });

  const deleteView = useMutation({
    mutationFn: (viewId: string) => api.deleteSavedView(projectId!, viewId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["saved-views", projectId] });
    },
  });

  const applySavedView = (view: SavedView) => {
    const f = view.filters ?? {};
    setSearchInput(f.q ?? "");
    setDebouncedSearch(f.q ?? "");
    setStatusFilter(f.status ?? "");
    setEnvironment(f.environment ?? "");
    setUserId(f.user_id ?? "");
    setPromptRevision(f.prompt_revision ?? "");
    setScoreName(f.score_name ?? "");
    setScoreMin(f.score_min ?? "");
    setScoreMax(f.score_max ?? "");
    if (f.environment || f.user_id || f.prompt_revision || f.score_name || f.score_min || f.score_max) {
      setShowFilters(true);
    }
    const next = new URLSearchParams();
    for (const [k, v] of Object.entries(f)) {
      if (v) next.set(k, v);
    }
    setParams(next, { replace: true });
  };

  // Sync external URL ?q=, ?prompt_revision=, ?environment= changes into local filters.
  const urlPromptRevision = params.get("prompt_revision") ?? "";
  const urlEnvironment = params.get("environment") ?? "";
  useEffect(() => {
    setSearchInput(urlSearch);
    setDebouncedSearch(urlSearch);
  }, [urlSearch]);
  useEffect(() => {
    if (urlPromptRevision) {
      setPromptRevision(urlPromptRevision);
      setShowFilters(true);
    }
  }, [urlPromptRevision]);
  useEffect(() => {
    if (urlEnvironment) {
      setEnvironment(urlEnvironment);
      setShowFilters(true);
    }
  }, [urlEnvironment]);

  // Debounce trace search by 250ms.
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(searchInput);
      const current = params.get("q") ?? "";
      if (searchInput !== current) {
        const next = new URLSearchParams(params);
        if (searchInput) next.set("q", searchInput);
        else next.delete("q");
        setParams(next, { replace: true });
      }
    }, 250);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchInput]);

  const parsedScoreMin =
    scoreMin.trim() !== "" && Number.isFinite(Number(scoreMin)) ? Number(scoreMin) : undefined;
  const parsedScoreMax =
    scoreMax.trim() !== "" && Number.isFinite(Number(scoreMax)) ? Number(scoreMax) : undefined;

  const stats = useQuery({
    queryKey: ["stats", projectId, hours],
    queryFn: () => api.projectStats(projectId!, hours),
    enabled: !!projectId,
    refetchInterval: 60_000,
    placeholderData: (previous) => previous,
  });

  const traces = useInfiniteQuery({
    queryKey: [
      "traces",
      projectId,
      statusFilter,
      debouncedSearch,
      environment,
      userId,
      promptRevision,
      scoreName,
      parsedScoreMin,
      parsedScoreMax,
    ],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) =>
      api.listTraces(projectId!, {
        status: statusFilter || undefined,
        q: debouncedSearch || undefined,
        environment: environment.trim() || undefined,
        user_id: userId.trim() || undefined,
        prompt_revision: promptRevision.trim() || undefined,
        score_name: scoreName.trim() || undefined,
        score_min: scoreName.trim() ? parsedScoreMin : undefined,
        score_max: scoreName.trim() ? parsedScoreMax : undefined,
        before: pageParam,
        limit: TRACE_PAGE_SIZE,
      }),
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
    enabled: !!projectId,
  });

  const quality = useQuery({
    queryKey: ["score-summary", projectId],
    queryFn: () => api.scoreSummary(projectId!),
    enabled: !!projectId,
  });

  // Unfiltered recent runs feed the per-agent panel.
  const recent = useQuery({
    queryKey: ["traces", projectId, "recent"],
    queryFn: () => api.listTraces(projectId!, { limit: 200 }),
    enabled: !!projectId,
  });

  // Live updates: refresh the list (debounced by react-query) on any event.
  useEffect(() => {
    if (!projectId) return;
    const unsubscribe = subscribeLive(
      projectId,
      (event) => {
        if (event.type === "trace.updated") {
          void queryClient.invalidateQueries({ queryKey: ["traces", projectId] });
          void queryClient.invalidateQueries({ queryKey: ["stats", projectId] });
        } else if (event.type === "score.created") {
          void queryClient.invalidateQueries({ queryKey: ["traces", projectId] });
          void queryClient.invalidateQueries({ queryKey: ["score-summary", projectId] });
        }
      },
      { onStatus: setLive },
    );
    return unsubscribe;
  }, [projectId, queryClient]);

  const pickCompare = (tracePk: string) => {
    if (compareBase === null) {
      setCompareBase(tracePk);
    } else if (compareBase === tracePk) {
      setCompareBase(null);
    } else {
      navigate(`/projects/${projectId}/compare?base=${compareBase}&other=${tracePk}`);
    }
  };

  const items = useMemo(() => {
    const seen = new Set<string>();
    const flat: TraceSummary[] = [];
    for (const page of traces.data?.pages ?? []) {
      for (const item of page.items) {
        if (!seen.has(item.id)) {
          seen.add(item.id);
          flat.push(item);
        }
      }
    }
    return flat;
  }, [traces.data]);

  const totalTraces = traces.data?.pages[0]?.total ?? 0;

  const activeFilterCount =
    (environment.trim() ? 1 : 0) +
    (userId.trim() ? 1 : 0) +
    (promptRevision.trim() ? 1 : 0) +
    (scoreName.trim() ? 1 : 0);

  const hasFilters =
    statusFilter !== "" ||
    debouncedSearch !== "" ||
    searchInput !== "" ||
    activeFilterCount > 0;

  const hasAny = items.length > 0 || hasFilters;

  const clearAllFilters = () => {
    setSearchInput("");
    setDebouncedSearch("");
    setStatusFilter("");
    setEnvironment("");
    setUserId("");
    setPromptRevision("");
    setScoreName("");
    setScoreMin("");
    setScoreMax("");
    const next = new URLSearchParams(params);
    for (const key of [
      "q",
      "environment",
      "user_id",
      "prompt_revision",
      "score_name",
      "score_min",
      "score_max",
    ]) {
      next.delete(key);
    }
    setParams(next, { replace: true });
  };

  const deltas = useMemo(
    () => (stats.data ? windowDeltas(stats.data.buckets) : null),
    [stats.data],
  );

  if (!projectId) return null;

  const windowLabel = WINDOWS.find((w) => w.hours === hours)?.label ?? `${hours}h`;
  const statusLabel = STATUS_FILTERS.find(([value]) => value === statusFilter)?.[1] ?? "Status";
  const scoreNames = (quality.data ?? []).map((s) => s.name);

  const actions = (
    <>
      {compareBase && (
        <span className="mono hidden items-center gap-1.5 rounded-lg border border-accent/40 bg-accent-soft px-2.5 py-1 text-[11px] text-accent sm:inline-flex">
          Pick a second trace
          <button
            type="button"
            aria-label="Cancel compare"
            className="opacity-70 hover:opacity-100"
            onClick={() => setCompareBase(null)}
          >
            ✕
          </button>
        </span>
      )}
      <span
        className={`mono inline-flex items-center gap-1.5 rounded-lg border border-hairline bg-surface-1 px-2.5 py-1 text-[11px] ${
          live ? "text-good" : "text-ink-muted"
        }`}
        title={live ? "Live updates connected" : "Live updates reconnecting"}
      >
        <span
          className={`h-1.5 w-1.5 rounded-full ${live ? "live-dot bg-good" : "bg-ink-muted"}`}
        />
        {live ? "Live" : "Offline"}
      </span>
    </>
  );

  const windowMenu = (
    <Menu
      label="Time window"
      triggerClassName="mono inline-flex items-center gap-1.5 rounded-lg border border-hairline bg-surface-2 px-2.5 py-1 text-xs text-ink hover:bg-surface-3"
      trigger={
        <>
          {windowLabel}
          <ChevronDownIcon size={12} />
        </>
      }
    >
      {(close) =>
        WINDOWS.map((w) => (
          <MenuItem
            key={w.hours}
            active={w.hours === hours}
            onSelect={() => {
              setHours(w.hours);
              close();
            }}
          >
            Last {w.label}
          </MenuItem>
        ))
      }
    </Menu>
  );

  const tableHeader = (
    <div className="border-b border-hairline">
      <div className="flex flex-wrap items-center gap-2 px-5 py-3.5">
        <h3 className="mono mr-auto text-[13px] text-ink-secondary">
          Trace Health
          {traces.data && (
            <span className="ml-2 text-ink-muted">
              · {totalTraces} trace{totalTraces === 1 ? "" : "s"}
            </span>
          )}
        </h3>
        <Menu
          label="Filter by status"
          triggerClassName={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition-colors hover:bg-surface-3 ${
            statusFilter
              ? "border-accent/50 bg-accent-soft text-accent"
              : "border-hairline bg-surface-2 text-ink"
          }`}
          trigger={
            <>
              <FilterIcon size={13} />
              {statusFilter ? statusLabel : "Status"}
            </>
          }
        >
          {(close) =>
            STATUS_FILTERS.map(([value, label]) => (
              <MenuItem
                key={value}
                active={statusFilter === value}
                onSelect={() => {
                  setStatusFilter(value);
                  close();
                }}
              >
                {label}
              </MenuItem>
            ))
          }
        </Menu>
        <button
          type="button"
          aria-expanded={showFilters}
          onClick={() => setShowFilters((v) => !v)}
          className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition-colors hover:bg-surface-3 ${
            activeFilterCount > 0 || showFilters
              ? "border-accent/50 bg-accent-soft text-accent"
              : "border-hairline bg-surface-2 text-ink"
          }`}
        >
          Filters{activeFilterCount > 0 ? ` (${activeFilterCount})` : ""}
        </button>
        {hasFilters && (
          <button
            type="button"
            onClick={clearAllFilters}
            className="mono text-xs text-ink-muted hover:text-ink"
          >
            Reset
          </button>
        )}
      </div>

      {/* Saved Views bar */}
      {((savedViews.data?.length ?? 0) > 0 || canSaveViews) && (
        <div className="flex flex-wrap items-center gap-2 border-t border-hairline bg-surface-1/60 px-5 py-2 text-xs">
          <span className="mono inline-flex items-center gap-1 text-[11px] text-ink-muted">
            <BookmarkIcon size={12} />
            Views:
          </span>
          {(savedViews.data ?? []).map((view) => (
            <span
              key={view.id}
              className="mono inline-flex items-center gap-1 rounded-full border border-hairline bg-surface-2 px-2.5 py-0.5 text-[11px] text-ink-secondary"
            >
              <button
                type="button"
                onClick={() => applySavedView(view)}
                className="hover:text-accent"
              >
                {view.name}
              </button>
              {canSaveViews && (
                <button
                  type="button"
                  aria-label={`Delete view ${view.name}`}
                  onClick={() => deleteView.mutate(view.id)}
                  className="ml-0.5 text-ink-muted hover:text-critical"
                >
                  ×
                </button>
              )}
            </span>
          ))}
          {canSaveViews &&
            (savingView ? (
              <form
                className="inline-flex items-center gap-1.5"
                onSubmit={(e: FormEvent) => {
                  e.preventDefault();
                  if (viewName.trim()) createView.mutate();
                }}
              >
                <TextInput
                  aria-label="Saved view name"
                  value={viewName}
                  onChange={(e) => setViewName(e.target.value)}
                  placeholder="View name…"
                  className="mono !w-36 !py-0.5 !text-xs"
                  autoFocus
                />
                <PrimaryButton
                  type="submit"
                  disabled={createView.isPending || !viewName.trim()}
                  className="!px-2 !py-0.5 text-xs"
                >
                  Save
                </PrimaryButton>
                <GhostButton
                  type="button"
                  onClick={() => {
                    setSavingView(false);
                    setViewName("");
                  }}
                  className="!px-2 !py-0.5 text-xs"
                >
                  Cancel
                </GhostButton>
              </form>
            ) : (
              <button
                type="button"
                onClick={() => setSavingView(true)}
                className="mono rounded-full border border-dashed border-hairline px-2.5 py-0.5 text-[11px] text-ink-muted hover:border-accent/60 hover:text-accent"
              >
                + Save view
              </button>
            ))}
        </div>
      )}

      {showFilters && (
        <div className="grid gap-2.5 border-t border-hairline bg-surface-2/30 px-5 py-3 sm:grid-cols-2 lg:grid-cols-6">
          <label className="flex flex-col gap-1 text-[11px] text-ink-muted">
            Environment
            <select
              aria-label="Filter by environment"
              value={environment}
              onChange={(e) => setEnvironment(e.target.value)}
              className="mono rounded-lg border border-hairline bg-surface-2 px-2 py-1.5 text-xs text-ink"
            >
              {ENV_PRESETS.map(([val, label]) => (
                <option key={val} value={val}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-[11px] text-ink-muted">
            User ID
            <TextInput
              aria-label="Filter by user ID"
              placeholder="e.g. user-42"
              value={userId}
              onChange={(e) => setUserId(e.target.value)}
              className="mono !py-1.5 !text-xs"
            />
          </label>
          <label className="flex flex-col gap-1 text-[11px] text-ink-muted">
            Prompt revision
            <TextInput
              aria-label="Filter by prompt revision"
              placeholder="e.g. v2 or hash"
              value={promptRevision}
              onChange={(e) => setPromptRevision(e.target.value)}
              className="mono !py-1.5 !text-xs"
            />
          </label>
          <label className="flex flex-col gap-1 text-[11px] text-ink-muted">
            Score name
            <TextInput
              aria-label="Filter by score name"
              placeholder="e.g. answer_relevance"
              list={scoreNames.length > 0 ? "overview-score-names" : undefined}
              value={scoreName}
              onChange={(e) => setScoreName(e.target.value)}
              className="mono !py-1.5 !text-xs"
            />
            {scoreNames.length > 0 && (
              <datalist id="overview-score-names">
                {scoreNames.map((n) => (
                  <option key={n} value={n} />
                ))}
              </datalist>
            )}
          </label>
          <label className="flex flex-col gap-1 text-[11px] text-ink-muted">
            Score min
            <TextInput
              aria-label="Minimum score"
              type="number"
              step="any"
              placeholder="0.0"
              disabled={!scoreName.trim()}
              value={scoreMin}
              onChange={(e) => setScoreMin(e.target.value)}
              className="mono !py-1.5 !text-xs disabled:opacity-50"
            />
          </label>
          <label className="flex flex-col gap-1 text-[11px] text-ink-muted">
            Score max
            <TextInput
              aria-label="Maximum score"
              type="number"
              step="any"
              placeholder="1.0"
              disabled={!scoreName.trim()}
              value={scoreMax}
              onChange={(e) => setScoreMax(e.target.value)}
              className="mono !py-1.5 !text-xs disabled:opacity-50"
            />
          </label>
        </div>
      )}
    </div>
  );

  return (
    <Layout
      title="Overview"
      actions={actions}
      traceSearch={{
        value: searchInput,
        onChange: setSearchInput,
        onSubmit: () => tableRef.current?.scrollIntoView(),
      }}
    >
      <div className="flex flex-col gap-5">
        {stats.isError ? (
          <div
            role="alert"
            className="card flex flex-wrap items-center justify-between gap-3 border-critical/40 bg-critical/10 px-4 py-3 text-sm"
          >
            <span className="text-critical">
              Failed to load project stats: {(stats.error as Error)?.message ?? "Request failed"}
            </span>
            <GhostButton
              type="button"
              className="!py-1 text-xs"
              onClick={() => void stats.refetch()}
            >
              Retry
            </GhostButton>
          </div>
        ) : stats.data ? (
          <KpiStrip>
            <StatTile
              icon={<CheckCircleIcon size={14} />}
              label="Success Rate"
              value={formatPercent(1 - stats.data.error_rate)}
              sub={`${formatCount(stats.data.error_count)} failed`}
              delta={
                deltas?.successPts != null && Math.abs(deltas.successPts) >= 0.1
                  ? {
                      text: `${Math.abs(deltas.successPts).toFixed(1)}pt`,
                      direction: deltas.successPts > 0 ? "up" : "down",
                      good: deltas.successPts > 0,
                    }
                  : null
              }
            />
            <StatTile
              icon={<ActivityIcon size={14} />}
              label={`Traces (${windowLabel})`}
              value={formatCount(stats.data.trace_count)}
              sub={`in the last ${windowLabel}`}
              delta={relativeDelta(deltas?.traces ?? null, true)}
            />
            <StatTile
              icon={<ClockIcon size={14} />}
              label="P95 Latency"
              value={formatDuration(stats.data.p95_duration_ms)}
              sub={`avg ${formatDuration(stats.data.avg_duration_ms)}`}
              delta={relativeDelta(deltas?.latency ?? null, false)}
            />
            <StatTile
              icon={<CoinIcon size={14} />}
              label="LLM Spend"
              value={formatCost(stats.data.total_cost_usd)}
              sub={`${formatTokens(
                stats.data.total_input_tokens + stats.data.total_output_tokens,
              )} tokens`}
              delta={relativeDelta(deltas?.cost ?? null, false)}
            />
          </KpiStrip>
        ) : stats.isLoading ? (
          <Spinner label="Loading stats…" />
        ) : null}

        {stats.data && (
          <div className="grid grid-cols-[minmax(0,1fr)] gap-5 xl:grid-cols-[minmax(0,7fr)_minmax(0,5fr)]">
            <TracesChart buckets={stats.data.buckets} controls={windowMenu} />
            <AgentBreakdown
              traces={recent.data?.items ?? []}
              onViewAll={() => tableRef.current?.scrollIntoView({ behavior: "smooth" })}
            />
          </div>
        )}

        {quality.data && <QualityCard summaries={quality.data} />}

        <div ref={tableRef} className="scroll-mt-28 lg:scroll-mt-20">
          {traces.isError ? (
            <EmptyState title="Could not load traces">
              <p role="alert" className="mt-1 text-critical">
                {(traces.error as Error)?.message ?? "Request failed"}
              </p>
              <div className="mt-4 flex justify-center">
                <GhostButton type="button" onClick={() => void traces.refetch()}>
                  Retry
                </GhostButton>
              </div>
            </EmptyState>
          ) : traces.isLoading ? (
            <Spinner label="Loading traces…" />
          ) : items.length === 0 && !hasAny ? (
            <OnboardingEmptyState projectId={projectId} />
          ) : (
            <div style={{ opacity: traces.isFetching && !traces.isLoading && !traces.isFetchingNextPage ? 0.75 : 1 }}>
              <TraceTable
                traces={items}
                projectId={projectId}
                compareBase={compareBase}
                onPickCompare={pickCompare}
                header={tableHeader}
              />
              {items.length === 0 && (
                <p className="mono mt-3 text-center text-xs text-ink-muted">
                  No traces match the current filters
                </p>
              )}
              {traces.hasNextPage && (
                <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
                  <span className="mono text-xs text-ink-muted tabular-nums">
                    Showing {items.length} of {totalTraces} traces
                  </span>
                  <GhostButton
                    type="button"
                    className="!py-1.5 text-xs"
                    disabled={traces.isFetchingNextPage}
                    onClick={() => void traces.fetchNextPage()}
                  >
                    {traces.isFetchingNextPage ? "Loading more…" : "Load more"}
                  </GhostButton>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </Layout>
  );
}

function OnboardingEmptyState({ projectId }: { projectId: string }) {
  return (
    <EmptyState title="No traces yet — instrument your app to see them here">
      <div className="mt-2 text-left">
        <p className="mb-2">Create an API key in Settings, then send your first trace:</p>
        <pre className="mono overflow-x-auto rounded-lg border border-hairline bg-surface-2 p-3 text-left text-[11px] leading-relaxed text-ink-secondary">
          {`pip install -e sdk

from agent_tracer import AgentTracer
tracer = AgentTracer(api_key="at_…")

with tracer.trace("my-agent"):
    with tracer.llm(model="claude-opus-5", messages=msgs) as llm:
        llm.set_output(reply)`}
        </pre>
        <Link
          to={`/projects/${projectId}/settings`}
          className="mt-3 inline-flex rounded-lg border border-hairline bg-surface-2 px-3 py-1.5 text-sm text-ink transition-colors hover:bg-surface-3"
        >
          Open Settings →
        </Link>
      </div>
    </EmptyState>
  );
}
