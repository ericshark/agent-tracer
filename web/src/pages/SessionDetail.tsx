import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";

import { JsonView } from "../components/JsonView";
import { Layout } from "../components/Layout";
import { ScoreChips } from "../components/Scores";
import { MetricRow } from "../components/StatTile";
import { EmptyState, LinkButton, Spinner, StatusBadge } from "../components/ui";
import { api } from "../lib/api";
import { formatCost, formatDuration, formatTimeAgo, formatTokens } from "../lib/format";

function previewText(val: unknown): string {
  if (val === null || val === undefined) return "—";
  if (typeof val === "string") return val.slice(0, 180);
  if (typeof val === "object") {
    const obj = val as Record<string, unknown>;
    if (typeof obj.question === "string") return obj.question.slice(0, 180);
    if (typeof obj.content === "string") return obj.content.slice(0, 180);
    if (typeof obj.reply === "string") return obj.reply.slice(0, 180);
    if (typeof obj.itinerary === "string") return obj.itinerary.slice(0, 180);
  }
  try {
    return JSON.stringify(val).slice(0, 180);
  } catch {
    return String(val).slice(0, 180);
  }
}

export function SessionDetailPage() {
  const { projectId, sessionId } = useParams<{ projectId: string; sessionId: string }>();
  const decodedSessionId = sessionId ? decodeURIComponent(sessionId) : "";
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  const session = useQuery({
    queryKey: ["session", projectId, decodedSessionId],
    queryFn: () => api.getSession(projectId!, decodedSessionId),
    enabled: !!projectId && !!decodedSessionId,
  });

  if (session.isError) {
    return (
      <Layout title="Session">
        <EmptyState title="Session not found">
          <p className="mt-1">{(session.error as Error).message}</p>
          <div className="mt-4 flex justify-center">
            <LinkButton to={`/projects/${projectId}/sessions`} variant="ghost">
              ← Back to sessions
            </LinkButton>
          </div>
        </EmptyState>
      </Layout>
    );
  }

  if (session.isLoading || !session.data) {
    return (
      <Layout title="Session">
        <Spinner label="Loading session timeline…" />
      </Layout>
    );
  }

  const data = session.data;

  return (
    <Layout title="Session">
      <nav className="mono mb-3 text-[11px] text-ink-muted">
        <Link to={`/projects/${projectId}/sessions`} className="hover:text-ink-secondary">
          Sessions
        </Link>
        <span className="mx-1.5">/</span>
        <span>{data.session_id}</span>
      </nav>

      <div className="mb-4 flex flex-wrap items-center gap-3">
        <h2 className="mono text-xl text-ink">{data.session_id}</h2>
        {data.user_id && (
          <span className="mono rounded-md border border-hairline bg-surface-1 px-2 py-0.5 text-xs text-ink-secondary">
            user: {data.user_id}
          </span>
        )}
      </div>

      <div className="mb-5">
        <MetricRow
          items={[
            { label: "Turns", value: data.trace_count },
            { label: "Errors", value: data.error_count },
            { label: "Total duration", value: formatDuration(data.total_duration_ms) },
            {
              label: "Tokens in / out",
              value: `${formatTokens(data.total_input_tokens)} / ${formatTokens(data.total_output_tokens)}`,
            },
            { label: "Cumulative spend", value: formatCost(data.total_cost_usd) },
          ]}
        />
      </div>

      <ol className="flex flex-col gap-3">
        {data.traces.map((turn, index) => {
          const isOpen = expanded[turn.id] ?? index === 0;
          return (
            <li key={turn.id} className="card overflow-hidden">
              <div className="flex flex-wrap items-center gap-3 px-4 py-3">
                <button
                  type="button"
                  aria-expanded={isOpen}
                  onClick={() => setExpanded((prev) => ({ ...prev, [turn.id]: !isOpen }))}
                  className="flex min-w-0 flex-1 items-center gap-3 text-left"
                >
                  <span className="mono grid h-6 w-6 shrink-0 place-items-center rounded-md border border-hairline bg-surface-2 text-[11px] text-ink-secondary">
                    {index + 1}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="mono truncate text-sm text-ink">{turn.name}</span>
                      <StatusBadge status={turn.status} />
                      {turn.scores && <ScoreChips scores={turn.scores} max={3} />}
                    </div>
                    <p className="mt-0.5 truncate text-xs text-ink-muted">
                      {previewText(turn.root_input)}
                    </p>
                  </div>
                </button>
                <div className="mono flex flex-wrap items-center gap-3 text-xs text-ink-muted tabular-nums">
                  <span>{formatDuration(turn.duration_ms)}</span>
                  <span>{formatTokens(turn.input_tokens + turn.output_tokens)} tok</span>
                  <span className="text-ink">{formatCost(turn.cost_usd)}</span>
                  <span>{formatTimeAgo(turn.started_at)}</span>
                  <Link
                    to={`/projects/${projectId}/traces/${turn.id}`}
                    className="rounded-md border border-hairline bg-surface-2 px-2.5 py-1 text-xs text-ink hover:border-accent/60 hover:text-accent"
                  >
                    Inspect waterfall →
                  </Link>
                </div>
              </div>

              {isOpen && (
                <div className="grid grid-cols-[minmax(0,1fr)] gap-4 border-t border-hairline bg-page/50 p-4 lg:grid-cols-2">
                  <div className="min-w-0">
                    <p className="mono mb-2 text-[11px] font-medium tracking-wider text-ink-muted uppercase">
                      Input
                    </p>
                    <JsonView value={turn.root_input} />
                  </div>
                  <div className="min-w-0">
                    <p className="mono mb-2 text-[11px] font-medium tracking-wider text-ink-muted uppercase">
                      Output
                    </p>
                    <JsonView value={turn.root_output} />
                  </div>
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </Layout>
  );
}
