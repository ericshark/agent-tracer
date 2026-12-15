import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ShareIcon } from "../components/icons";
import { Layout } from "../components/Layout";
import { RunOutcomeSection } from "../components/RunOutcome";
import { ScoreChips } from "../components/Scores";
import { ShareModal } from "../components/ShareModal";
import { MetricRow } from "../components/StatTile";
import { SpanInspector } from "../components/SpanInspector";
import { Waterfall } from "../components/Waterfall";
import {
  EmptyState,
  GhostButton,
  LinkButton,
  Modal,
  PrimaryButton,
  Spinner,
  StatusBadge,
} from "../components/ui";
import { api } from "../lib/api";
import { formatCost, formatDuration, formatTokens } from "../lib/format";
import { pickDefaultSpan } from "../lib/spanTree";
import { subscribeLive } from "../lib/sse";
import { canEditRole, type Span } from "../lib/types";

export function TraceDetailPage() {
  const { projectId, tracePk } = useParams<{ projectId: string; tracePk: string }>();
  const [searchParams] = useSearchParams();
  const requestedSpan = searchParams.get("span");
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [selectedSpanId, setSelectedSpanId] = useState<string | null>(null);
  const [sharing, setSharing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const projects = useQuery({ queryKey: ["projects"], queryFn: api.listProjects });
  const project = projects.data?.find((p) => p.id === projectId);
  const editable = canEditRole(project?.my_role);

  // Reset selected span when navigating to a different trace.
  useEffect(() => {
    setSelectedSpanId(null);
  }, [tracePk]);

  const trace = useQuery({
    queryKey: ["trace", tracePk],
    queryFn: () => api.getTrace(tracePk!),
    enabled: !!tracePk,
    placeholderData: (previous) => previous,
  });

  const remove = useMutation({
    mutationFn: () => api.deleteTrace(tracePk!),
    onSuccess: () => {
      if (projectId) {
        void queryClient.invalidateQueries({ queryKey: ["traces", projectId] });
        void queryClient.invalidateQueries({ queryKey: ["stats", projectId] });
      }
      navigate(`/projects/${projectId}`);
    },
  });

  // Follow live updates while this trace is running.
  const traceId = trace.data?.trace_id;
  const isRunning = trace.data?.status === "running";
  useEffect(() => {
    if (!projectId || !traceId || !isRunning) return;
    return subscribeLive(
      projectId,
      () => void queryClient.invalidateQueries({ queryKey: ["trace", tracePk] }),
      { traceId },
    );
  }, [projectId, traceId, isRunning, tracePk, queryClient]);

  const spans = useMemo(() => trace.data?.spans ?? [], [trace.data?.spans]);

  // Select ?span=<span_id|id> if deep-linked from global span search, else innermost failure / root.
  useEffect(() => {
    if (!spans.length) return;
    if (requestedSpan) {
      const hit = spans.find((s) => s.span_id === requestedSpan || s.id === requestedSpan);
      if (hit) {
        setSelectedSpanId(hit.id);
        return;
      }
    }
    if (!selectedSpanId) {
      setSelectedSpanId(pickDefaultSpan(spans)?.id ?? null);
    }
  }, [spans, selectedSpanId, requestedSpan]);

  const selectedSpan: Span | null =
    spans.find((s) => s.id === selectedSpanId) ?? null;

  if (trace.isError) {
    return (
      <Layout title="Trace">
        <EmptyState title="Could not load trace">
          <p className="mt-1">{(trace.error as Error)?.message ?? "This trace may have been deleted."}</p>
          <div className="mt-4 flex justify-center gap-2">
            <LinkButton to={`/projects/${projectId}`} variant="ghost">
              ← Back to overview
            </LinkButton>
          </div>
        </EmptyState>
      </Layout>
    );
  }

  if (trace.isLoading || !trace.data) {
    return (
      <Layout title="Trace">
        <Spinner label="Loading trace…" />
      </Layout>
    );
  }

  const data = trace.data;

  return (
    <Layout
      title="Trace"
      actions={
        editable ? (
          <div className="flex items-center gap-2">
            <GhostButton onClick={() => setSharing(true)} className="!py-1 text-xs">
              <ShareIcon size={13} />
              Share
            </GhostButton>
            <GhostButton
              onClick={() => {
                remove.reset();
                setConfirmDelete(true);
              }}
              className="!py-1 text-xs hover:!text-critical"
            >
              Delete
            </GhostButton>
          </div>
        ) : undefined
      }
    >
      <nav className="mono mb-3 text-[11px] text-ink-muted">
        <Link to={`/projects/${projectId}`} className="hover:text-ink-secondary">
          Overview
        </Link>
        <span className="mx-1.5">/</span>
        <span>{data.trace_id.slice(0, 16)}…</span>
      </nav>

      <div className="mb-4 flex flex-wrap items-center gap-3">
        <h2 className="mono text-xl text-ink">{data.name}</h2>
        <StatusBadge status={data.status} />
        {data.scores && <ScoreChips scores={data.scores} max={6} />}
      </div>

      <RunOutcomeSection
        traceName={data.name}
        git={data.git}
        testResults={data.test_results}
      />

      <div className="mb-5">
        <MetricRow
          items={[
            { label: "Duration", value: formatDuration(data.duration_ms) },
            { label: "Spans", value: data.span_count },
            { label: "LLM calls", value: data.llm_call_count },
            {
              label: "Tokens in / out",
              value: `${formatTokens(data.input_tokens)} / ${formatTokens(data.output_tokens)}`,
            },
            { label: "Cost", value: formatCost(data.cost_usd) },
            {
              label: "Session",
              value: data.session_id ? (
                <Link
                  to={`/projects/${projectId}/sessions/${encodeURIComponent(data.session_id)}`}
                  className="text-accent hover:underline"
                >
                  {data.session_id}
                </Link>
              ) : (
                "—"
              ),
            },
          ]}
        />
      </div>

      <div className="grid grid-cols-[minmax(0,1fr)] gap-5 xl:grid-cols-[minmax(0,7fr)_minmax(0,5fr)]">
        <div className="min-w-0">
          <Waterfall
            spans={spans}
            selectedId={selectedSpanId}
            onSelect={(span) => setSelectedSpanId(span.id)}
          />
        </div>
        <div className="min-h-[420px] min-w-0 xl:sticky xl:top-[72px] xl:max-h-[calc(100vh-6rem)]">
          {selectedSpan ? (
            <SpanInspector
              span={selectedSpan}
              projectId={projectId}
              tracePk={tracePk}
              traceEnvironment={data.environment}
            />
          ) : (
            <div className="card grid h-full place-items-center text-sm text-ink-muted">
              Select a span to inspect it
            </div>
          )}
        </div>
      </div>

      {sharing && tracePk && <ShareModal tracePk={tracePk} onClose={() => setSharing(false)} />}

      {confirmDelete && (
        <Modal
          title="Delete trace"
          onClose={() => {
            if (!remove.isPending) setConfirmDelete(false);
          }}
        >
          <p className="text-sm text-ink-secondary">
            Permanently delete trace <span className="mono text-ink">{data.name}</span> (
            <span className="mono text-ink">{data.trace_id.slice(0, 12)}</span>) and all of its
            spans and scores?
          </p>
          {remove.isError && (
            <p role="alert" className="mt-3 text-xs text-critical">
              {(remove.error as Error).message}
            </p>
          )}
          <div className="mt-5 flex justify-end gap-2">
            <GhostButton
              type="button"
              disabled={remove.isPending}
              onClick={() => setConfirmDelete(false)}
            >
              Cancel
            </GhostButton>
            <PrimaryButton
              type="button"
              disabled={remove.isPending}
              onClick={() => remove.mutate()}
              className="!bg-critical !text-white hover:!bg-critical/90"
            >
              {remove.isPending ? "Deleting…" : "Delete trace"}
            </PrimaryButton>
          </div>
        </Modal>
      )}
    </Layout>
  );
}
