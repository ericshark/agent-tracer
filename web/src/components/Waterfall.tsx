import { useMemo, useRef, useState, type KeyboardEvent } from "react";

import { formatDuration } from "../lib/format";
import { buildSpanTree, timeExtent, type SpanNode } from "../lib/spanTree";
import type { Span, SpanKind } from "../lib/types";
import { KIND_COLOR, KindBadge } from "./ui";

const ROW_HEIGHT = 32;
const BAR_HEIGHT = 6;

const LEGEND_KINDS: SpanKind[] = ["AGENT", "LLM", "TOOL", "CHAIN", "RETRIEVER", "GUARDRAIL"];

export function Waterfall({
  spans,
  selectedId,
  onSelect,
}: {
  spans: Span[];
  selectedId: string | null;
  onSelect: (span: Span) => void;
}) {
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const rowRefs = useRef<Map<string, HTMLDivElement>>(new Map());
  const roots = useMemo(() => buildSpanTree(spans), [spans]);
  const extent = useMemo(() => timeExtent(spans), [spans]);
  const total = extent.end - extent.start;

  const visible = useMemo(() => {
    const out: SpanNode[] = [];
    const walk = (nodes: SpanNode[]) => {
      for (const node of nodes) {
        out.push(node);
        if (!collapsed.has(node.span.span_id)) walk(node.children);
      }
    };
    walk(roots);
    return out;
  }, [roots, collapsed]);

  const presentKinds = useMemo(() => {
    const kinds = new Set(spans.map((s) => s.kind));
    return LEGEND_KINDS.filter((k) => kinds.has(k)).concat(
      [...kinds].filter((k) => !LEGEND_KINDS.includes(k)) as SpanKind[],
    );
  }, [spans]);

  const toggle = (spanId: string) => {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(spanId)) next.delete(spanId);
      else next.add(spanId);
      return next;
    });
  };

  const focusNode = (target: SpanNode) => {
    onSelect(target.span);
    rowRefs.current.get(target.span.id)?.focus();
  };

  const activeId = visible.some((n) => n.span.id === selectedId)
    ? selectedId
    : (visible[0]?.span.id ?? null);

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>, index: number, node: SpanNode) => {
    const span = node.span;
    const hasChildren = node.children.length > 0;
    const isCollapsed = collapsed.has(span.span_id);

    switch (event.key) {
      case "ArrowDown": {
        event.preventDefault();
        const next = visible[index + 1];
        if (next) focusNode(next);
        break;
      }
      case "ArrowUp": {
        event.preventDefault();
        const prev = visible[index - 1];
        if (prev) focusNode(prev);
        break;
      }
      case "ArrowRight": {
        event.preventDefault();
        if (hasChildren && isCollapsed) {
          toggle(span.span_id);
        } else if (hasChildren && !isCollapsed) {
          const firstChild = node.children[0];
          if (firstChild) focusNode(firstChild);
        }
        break;
      }
      case "ArrowLeft": {
        event.preventDefault();
        if (hasChildren && !isCollapsed) {
          toggle(span.span_id);
        } else if (span.parent_span_id) {
          const parent = visible.find((n) => n.span.span_id === span.parent_span_id);
          if (parent) focusNode(parent);
        }
        break;
      }
      case "Home": {
        event.preventDefault();
        if (visible[0]) focusNode(visible[0]);
        break;
      }
      case "End": {
        event.preventDefault();
        const last = visible[visible.length - 1];
        if (last) focusNode(last);
        break;
      }
      case "Enter":
      case " ": {
        event.preventDefault();
        onSelect(span);
        break;
      }
    }
  };

  return (
    <div className="card overflow-hidden">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-b border-hairline px-5 py-3">
        <h3 className="mono text-[13px] text-ink-secondary">Execution Timeline</h3>
        <div className="flex flex-wrap items-center gap-3">
          {presentKinds.map((kind) => (
            <KindBadge key={kind} kind={kind} />
          ))}
        </div>
        <span className="mono ml-auto text-[11px] text-ink-muted tabular-nums">
          {formatDuration(total)} total
        </span>
      </div>

      <div className="overflow-x-auto">
        <div className="min-w-[640px]" role="tree" aria-label="Execution timeline">
          {visible.map((node, index) => {
            const span = node.span;
            const start = new Date(span.started_at).getTime();
            const end = span.ended_at ? new Date(span.ended_at).getTime() : extent.end;
            const leftPct = ((start - extent.start) / total) * 100;
            const widthPct = Math.max(0.4, ((end - start) / total) * 100);
            const isSelected = span.id === selectedId;
            const hasChildren = node.children.length > 0;
            const isCollapsed = collapsed.has(span.span_id);
            const running = span.status === "running";

            return (
              <div
                key={span.span_id}
                ref={(el) => {
                  if (el) rowRefs.current.set(span.id, el);
                  else rowRefs.current.delete(span.id);
                }}
                role="treeitem"
                tabIndex={span.id === activeId ? 0 : -1}
                aria-selected={isSelected}
                aria-level={node.depth + 1}
                aria-expanded={hasChildren ? !isCollapsed : undefined}
                onClick={() => onSelect(span)}
                onKeyDown={(event) => handleKeyDown(event, index, node)}
                className={`grid w-full cursor-pointer grid-cols-[minmax(220px,300px)_1fr] items-center gap-2 border-b border-hairline px-3 text-left transition-colors last:border-0 ${
                  isSelected ? "bg-accent-soft shadow-[inset_2px_0_0_var(--accent)]" : "hover:bg-surface-2/60"
                }`}
                style={{ height: ROW_HEIGHT }}
              >
                {/* tree cell */}
                <div
                  className="flex min-w-0 items-center gap-1.5"
                  style={{ paddingLeft: node.depth * 16 }}
                >
                  {hasChildren ? (
                    <button
                      type="button"
                      tabIndex={-1}
                      aria-label={isCollapsed ? `Expand ${span.name}` : `Collapse ${span.name}`}
                      onClick={(event) => {
                        event.stopPropagation();
                        toggle(span.span_id);
                      }}
                      className="grid h-4 w-4 shrink-0 place-items-center rounded text-[9px] text-ink-muted hover:bg-surface-2"
                    >
                      {isCollapsed ? "▶" : "▼"}
                    </button>
                  ) : (
                    <span className="w-4 shrink-0" aria-hidden />
                  )}
                  <span
                    aria-hidden
                    className="h-2 w-2 shrink-0 rounded-[2px]"
                    style={{ background: KIND_COLOR[span.kind] ?? KIND_COLOR.UNKNOWN }}
                  />
                  <span className="mono truncate text-[12.5px] text-ink">{span.name}</span>
                  {span.status === "error" && (
                    <span className="shrink-0 text-[11px] font-semibold text-critical" title="Error">
                      ✕
                    </span>
                  )}
                  {running && (
                    <span className="live-dot shrink-0 text-[9px] text-accent" title="Running">
                      ●
                    </span>
                  )}
                </div>

                {/* timing cell, drawn over a faint dotted track */}
                <div className="relative block h-full" aria-hidden>
                  <span className="absolute inset-x-0 top-1/2 h-px -translate-y-1/2 border-t border-dotted border-baseline" />
                  <span
                    className={`absolute top-1/2 -translate-y-1/2 rounded-full ${running ? "live-dot" : ""}`}
                    style={{
                      left: `${leftPct}%`,
                      width: `${widthPct}%`,
                      height: BAR_HEIGHT,
                      background: KIND_COLOR[span.kind] ?? KIND_COLOR.UNKNOWN,
                    }}
                  />
                  <span
                    className="mono absolute top-1/2 -translate-y-1/2 whitespace-nowrap text-[10px] text-ink-muted tabular-nums"
                    style={
                      leftPct + widthPct < 82
                        ? { left: `calc(${leftPct + widthPct}% + 6px)` }
                        : { right: `calc(${100 - leftPct}% + 6px)` }
                    }
                  >
                    {running ? "running" : formatDuration(span.duration_ms)}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
