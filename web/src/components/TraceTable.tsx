import { useMemo, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { formatCost, formatDuration, formatTimeAgo, formatTokens } from "../lib/format";
import type { TraceStatus, TraceSummary } from "../lib/types";
import { TestResultsBadge } from "./RunOutcome";
import { ScoreChips } from "./Scores";
import { DotMeter, StatusBadge } from "./ui";

const STATUS_COLOR: Record<TraceStatus, string> = {
  ok: "var(--status-good)",
  error: "var(--status-critical)",
  running: "var(--status-info)",
};

export function TraceTable({
  traces,
  projectId,
  compareBase,
  onPickCompare,
  header,
}: {
  traces: TraceSummary[];
  projectId: string;
  compareBase?: string | null;
  onPickCompare?: (tracePk: string) => void;
  header?: ReactNode;
}) {
  // Duration bars are relative to the slowest trace in view.
  const maxDuration = useMemo(
    () => Math.max(1, ...traces.map((t) => t.duration_ms ?? 0)),
    [traces],
  );

  return (
    <div className="card">
      {header}
      <div className="trace-list overflow-clip rounded-b-[12px]">
        <table className="mono w-full table-fixed text-[13px]">
          <thead>
            <tr className="border-b border-hairline text-left text-xs text-ink-secondary">
              <th className="px-3 py-2.5 font-medium">Trace</th>
              <th className="w-[108px] px-2 py-2.5 font-medium">Status</th>
              <th className="trace-duration w-[88px] px-2 py-2.5 font-medium">Duration</th>
              <th className="w-[90px] px-2 py-2.5 text-right font-medium">Spans</th>
              <th className="w-[72px] px-2 py-2.5 text-right font-medium">Tokens</th>
              <th className="w-[86px] px-2 py-2.5 text-right font-medium">Cost</th>
              <th className="w-[120px] px-2 py-2.5 font-medium">Scores</th>
              <th className="w-[94px] px-2 py-2.5 text-right font-medium">Started</th>
              {onPickCompare && <th className="w-[112px] px-3 py-2.5 text-right font-medium">Actions</th>}
            </tr>
          </thead>
          <tbody>
            {traces.map((trace) => {
              const isBase = compareBase === trace.id;
              return (
                <tr
                  key={trace.id}
                  className={`border-b border-hairline transition-colors last:border-0 ${
                    isBase ? "bg-accent-soft" : "hover:bg-surface-2/60"
                  }`}
                >
                  <td data-label="Trace" className="px-3 py-2.5">
                    <div className="flex min-w-0 items-center gap-3">
                      <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full border border-hairline bg-surface-2 text-[11px] text-ink-secondary uppercase">
                        {trace.name.slice(0, 1)}
                      </span>
                      <div className="min-w-0">
                        <Link
                          to={`/projects/${projectId}/traces/${trace.id}`}
                          title={trace.name}
                          className="block truncate text-ink hover:text-accent"
                        >
                          {trace.name}
                        </Link>
                        <span className="block truncate text-[10.5px] text-ink-muted">
                          {trace.trace_id.slice(0, 8)}
                          {trace.git?.branch && <> · {trace.git.branch}</>}
                          {trace.session_id && (
                            <>
                              {" · "}
                              <Link
                                to={`/projects/${projectId}/sessions/${encodeURIComponent(trace.session_id)}`}
                                title={trace.session_id}
                                className="hover:text-accent hover:underline"
                              >
                                {trace.session_id}
                              </Link>
                            </>
                          )}
                        </span>
                        {trace.test_results && (
                          <div className="mt-1">
                            <TestResultsBadge results={trace.test_results} compact />
                          </div>
                        )}
                      </div>
                    </div>
                  </td>
                  <td data-label="Status" className="px-2 py-2.5">
                    <StatusBadge status={trace.status} />
                  </td>
                  <td data-label="Duration" className="px-2 py-2.5">
                    <div className="flex items-center gap-2">
                      <DotMeter
                        value={(trace.duration_ms ?? 0) / maxDuration}
                        color={STATUS_COLOR[trace.status]}
                        className="trace-meter"
                        columns={28}
                        rows={4}
                        label={formatDuration(trace.duration_ms)}
                      />
                      <span className="shrink-0 text-[11px] text-ink-secondary tabular-nums">
                        {formatDuration(trace.duration_ms)}
                      </span>
                    </div>
                  </td>
                  <td data-label="Spans" className="px-2 py-2.5 text-right wrap-anywhere text-ink-secondary tabular-nums">
                    {trace.span_count}
                    {trace.llm_call_count > 0 && (
                      <span className="text-ink-muted"> · {trace.llm_call_count} llm</span>
                    )}
                  </td>
                  <td data-label="Tokens" className="px-2 py-2.5 text-right wrap-anywhere text-ink-secondary tabular-nums">
                    {formatTokens(trace.input_tokens + trace.output_tokens)}
                  </td>
                  <td data-label="Cost" className="px-2 py-2.5 text-right wrap-anywhere text-ink tabular-nums">
                    {formatCost(trace.cost_usd)}
                  </td>
                  <td data-label="Scores" className="px-2 py-2.5">
                    <ScoreChips scores={trace.scores} max={2} />
                  </td>
                  <td
                    data-label="Started"
                    className="px-2 py-2.5 text-right wrap-anywhere text-xs text-ink-muted"
                    title={new Date(trace.started_at).toLocaleString()}
                  >
                    {formatTimeAgo(trace.started_at)}
                  </td>
                  {onPickCompare && (
                    <td data-label="Actions" className="px-3 py-2.5 text-right">
                      <button
                        type="button"
                        onClick={() => onPickCompare(trace.id)}
                        className={`rounded-md border px-2 py-1.5 text-[11px] transition-colors ${
                          isBase
                            ? "border-accent/60 text-accent"
                            : "border-hairline text-ink-muted hover:bg-surface-2 hover:text-ink"
                        }`}
                      >
                        {isBase ? "Base ✓" : compareBase ? "Compare ↔" : "Compare"}
                      </button>
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
