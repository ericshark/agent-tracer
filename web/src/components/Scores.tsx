import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../lib/api";
import { formatScore, formatTimeAgo } from "../lib/format";
import type { ClaimVerdict, EvalResult, Score } from "../lib/types";
import { GhostButton, Modal, PrimaryButton, Spinner, TextInput } from "./ui";

const CLAIM_TONE: Record<ClaimVerdict["verdict"], string> = {
  supported: "border-good/40 bg-good/10 text-good",
  unsupported: "border-warning/45 bg-warning/10 text-warning",
  contradicted: "border-critical/45 bg-critical/10 text-critical",
};

export function extractClaims(meta: Record<string, unknown> | null | undefined): ClaimVerdict[] {
  const raw = meta?.claims;
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (item): item is ClaimVerdict =>
      Boolean(item) &&
      typeof item === "object" &&
      typeof (item as ClaimVerdict).claim === "string" &&
      typeof (item as ClaimVerdict).verdict === "string",
  );
}

export function ClaimBreakdown({
  meta,
  compact = false,
}: {
  meta: Record<string, unknown> | null | undefined;
  compact?: boolean;
}) {
  const claims = extractClaims(meta);
  if (claims.length === 0) return null;
  const flagged = claims.filter((c) => c.verdict !== "supported").length;
  return (
    <details className="mt-1.5 text-left" open={!compact && flagged > 0 && claims.length <= 6}>
      <summary className="mono cursor-pointer text-[10.5px] text-ink-muted hover:text-ink-secondary">
        {claims.length} claim{claims.length === 1 ? "" : "s"}
        {flagged > 0 ? ` · ${flagged} flagged` : " · all supported"}
      </summary>
      <ul className="mt-1.5 flex flex-col gap-1.5">
        {claims.map((item, idx) => (
          <li
            key={idx}
            className="rounded-md border border-hairline bg-page px-2.5 py-1.5 text-[11px]"
          >
            <div className="flex items-start gap-1.5">
              <span
                className={`mono shrink-0 rounded border px-1.5 py-[1px] text-[10px] ${
                  CLAIM_TONE[item.verdict] ?? "border-hairline text-ink-muted"
                }`}
              >
                {item.verdict}
              </span>
              <span className="text-ink-secondary">{item.claim}</span>
            </div>
            {item.evidence && (
              <p className="mt-1 text-[10.5px] text-ink-muted">{item.evidence}</p>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

/**
 * Tone for a score value. Only 0–1 values get a judgement color; anything else
 * (labels, counts, arbitrary scales) stays neutral rather than guessing.
 */
export function scoreTone(value: number | string | null | undefined): string {
  if (typeof value !== "number" || value < 0 || value > 1) return "text-ink-secondary";
  if (value >= 0.8) return "text-good";
  if (value >= 0.5) return "text-warning";
  return "text-critical";
}

export function ScoreChip({
  name,
  value,
}: {
  name: string;
  value: number | string | null | undefined;
}) {
  return (
    <span
      className="mono inline-flex max-w-[min(100%,180px)] items-center gap-1.5 rounded-md border border-hairline bg-surface-2 px-1.5 py-0.5 text-[10.5px]"
      title={`${name}: ${formatScore(value)}`}
    >
      <span className="truncate text-ink-muted">{name}</span>
      <span className={`max-w-[70%] shrink-0 truncate tabular-nums ${scoreTone(value)}`}>{formatScore(value)}</span>
    </span>
  );
}

/** Up to `max` chips, then a "+n" overflow marker. */
export function ScoreChips({
  scores,
  max = 3,
}: {
  scores: Record<string, number | string> | null | undefined;
  max?: number;
}) {
  const entries = Object.entries(scores ?? {});
  if (entries.length === 0) return <span className="text-ink-muted">—</span>;
  return (
    <span className="inline-flex max-w-full flex-wrap items-center gap-1">
      {entries.slice(0, max).map(([name, value]) => (
        <ScoreChip key={name} name={name} value={value} />
      ))}
      {entries.length > max && (
        <span className="mono text-[10.5px] text-ink-muted">+{entries.length - max}</span>
      )}
    </span>
  );
}

const SOURCE_LABEL: Record<Score["source"], string> = {
  sdk: "SDK",
  api: "API",
  human: "Human",
  evaluator: "Evaluator",
};

function parseValue(raw: string): number | boolean | string {
  const trimmed = raw.trim();
  if (trimmed === "true") return true;
  if (trimmed === "false") return false;
  const asNumber = Number(trimmed);
  return trimmed !== "" && Number.isFinite(asNumber) ? asNumber : trimmed;
}

/** Scores for a trace, optionally narrowed to one span, with an annotate form & inline evaluator runner. */
export function ScoresPanel({
  tracePk,
  spanPk,
  projectId,
  readOnly,
}: {
  tracePk: string;
  spanPk?: string | null;
  projectId?: string;
  readOnly?: boolean;
}) {
  const queryClient = useQueryClient();
  const [name, setName] = useState("quality");
  const [value, setValue] = useState("");
  const [comment, setComment] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [evaluating, setEvaluating] = useState(false);

  const scores = useQuery({
    queryKey: ["scores", tracePk],
    queryFn: () => api.listScores(tracePk),
  });

  const configs = useQuery({
    queryKey: ["score-configs", projectId],
    queryFn: () => api.listScoreConfigs(projectId!),
    enabled: !!projectId && !readOnly,
    staleTime: 30_000,
  });

  const matchedConfig = (configs.data ?? []).find((c) => c.name === name.trim()) ?? null;

  useEffect(() => {
    setValidationError(null);
    if (matchedConfig?.data_type === "categorical" && matchedConfig.categories?.length) {
      if (!matchedConfig.categories.includes(value)) {
        setValue(matchedConfig.categories[0]);
      }
    }
  }, [matchedConfig?.id, matchedConfig?.data_type]);

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["scores", tracePk] });
    void queryClient.invalidateQueries({ queryKey: ["trace", tracePk] });
    if (projectId) {
      void queryClient.invalidateQueries({ queryKey: ["score-summary", projectId] });
    }
  };

  const create = useMutation({
    mutationFn: (override?: number | boolean | string) => {
      let parsed: number | boolean | string;
      if (override !== undefined) {
        parsed = override;
      } else if (matchedConfig?.data_type === "categorical") {
        parsed = value.trim();
      } else if (matchedConfig?.data_type === "numeric") {
        parsed = Number(value.trim());
      } else {
        parsed = parseValue(value);
      }
      return api.createScore(tracePk, {
        name: name.trim(),
        value: parsed,
        span_pk: spanPk ?? null,
        comment: comment.trim() || undefined,
      });
    },
    onSuccess: () => {
      if (matchedConfig?.data_type !== "categorical") setValue("");
      setComment("");
      setValidationError(null);
      refresh();
    },
  });

  const remove = useMutation({
    mutationFn: (scoreId: string) => api.deleteScore(scoreId),
    onSuccess: refresh,
  });

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setValidationError(null);
    const trimmedName = name.trim();
    const trimmedValue = value.trim();
    if (!trimmedName || !trimmedValue || create.isPending) return;

    if (matchedConfig?.data_type === "numeric") {
      const num = Number(trimmedValue);
      if (!Number.isFinite(num)) {
        setValidationError("Enter a valid number.");
        return;
      }
      if (matchedConfig.min_value !== null && num < matchedConfig.min_value) {
        setValidationError(`Value must be at least ${matchedConfig.min_value}.`);
        return;
      }
      if (matchedConfig.max_value !== null && num > matchedConfig.max_value) {
        setValidationError(`Value must be at most ${matchedConfig.max_value}.`);
        return;
      }
    }
    if (
      matchedConfig?.data_type === "categorical" &&
      matchedConfig.categories?.length &&
      !matchedConfig.categories.includes(trimmedValue)
    ) {
      setValidationError(`Choose one of: ${matchedConfig.categories.join(", ")}`);
      return;
    }

    create.mutate(undefined);
  };

  const shown = (scores.data ?? []).filter((s) => (spanPk ? s.span_pk === spanPk : true));
  const canSubmit = name.trim() !== "" && value.trim() !== "" && !create.isPending;
  const datalistId = `score-config-names-${tracePk}`;

  return (
    <div className="flex flex-col gap-4">
      {!readOnly && projectId && (
        <div className="flex items-center justify-between gap-2">
          <span className="mono text-[11px] text-ink-muted">
            {shown.length} score{shown.length === 1 ? "" : "s"}
          </span>
          <GhostButton
            type="button"
            className="!px-2.5 !py-1 text-xs"
            onClick={() => setEvaluating(true)}
          >
            Run evaluators
          </GhostButton>
        </div>
      )}

      {scores.isLoading ? (
        <Spinner />
      ) : shown.length === 0 ? (
        <p className="py-4 text-center text-xs text-ink-muted">
          No scores on this {spanPk ? "span" : "trace"} yet
        </p>
      ) : (
        <ul className="flex flex-col gap-1.5">
          {shown.map((score) => (
            <li key={score.id} className="rounded-lg bg-surface-2 px-3 py-2">
              <div className="flex items-center gap-2">
                <span className="mono min-w-0 flex-1 truncate text-xs text-ink">{score.name}</span>
                <span
                  className={`mono text-sm tabular-nums ${scoreTone(score.value ?? score.string_value)}`}
                >
                  {formatScore(score.value ?? score.string_value)}
                </span>
                {!readOnly && (
                  <button
                    type="button"
                    aria-label={`Delete score ${score.name}`}
                    className="text-ink-muted hover:text-critical"
                    onClick={() => remove.mutate(score.id)}
                  >
                    ✕
                  </button>
                )}
              </div>
              <p className="mono mt-0.5 text-[10.5px] text-ink-muted">
                {SOURCE_LABEL[score.source]} · {formatTimeAgo(score.created_at)}
              </p>
              {score.comment && (
                <p className="mt-1 text-xs whitespace-pre-wrap text-ink-secondary">
                  {score.comment}
                </p>
              )}
              <ClaimBreakdown meta={score.meta} />
            </li>
          ))}
        </ul>
      )}

      {remove.isError && (
        <p role="alert" className="text-xs text-critical">
          {(remove.error as Error).message}
        </p>
      )}

      {!readOnly && (
        <form
          className="flex flex-col gap-2 border-t border-hairline pt-3"
          onSubmit={handleSubmit}
        >
          <p className="mono text-[11px] text-ink-muted">Annotate</p>
          {(configs.data ?? []).length > 0 && (
            <div className="flex flex-wrap gap-1">
              {configs.data!.map((cfg) => (
                <button
                  key={cfg.id}
                  type="button"
                  onClick={() => {
                    setName(cfg.name);
                    setValidationError(null);
                    if (cfg.data_type === "categorical" && cfg.categories?.length) {
                      setValue(cfg.categories[0]);
                    } else {
                      setValue("");
                    }
                  }}
                  className={`mono rounded-md border px-1.5 py-0.5 text-[10.5px] transition-colors ${
                    matchedConfig?.id === cfg.id
                      ? "border-accent/60 bg-accent-soft text-accent"
                      : "border-hairline bg-surface-2 text-ink-muted hover:text-ink"
                  }`}
                >
                  {cfg.name}
                </button>
              ))}
            </div>
          )}
          <div className="flex gap-2">
            <TextInput
              aria-label="Score name"
              placeholder="name"
              list={(configs.data ?? []).length > 0 ? datalistId : undefined}
              value={name}
              onChange={(e) => {
                setName(e.target.value);
                setValidationError(null);
              }}
              className="mono min-w-0 flex-1 !text-xs"
            />
            {(configs.data ?? []).length > 0 && (
              <datalist id={datalistId}>
                {configs.data!.map((cfg) => (
                  <option key={cfg.id} value={cfg.name} />
                ))}
              </datalist>
            )}
            {matchedConfig?.data_type === "categorical" && matchedConfig.categories?.length ? (
              <select
                aria-label="Score value"
                value={value}
                onChange={(e) => {
                  setValue(e.target.value);
                  setValidationError(null);
                }}
                className="mono w-32 min-w-0 shrink rounded-lg border border-hairline bg-surface-2 px-2 py-1.5 text-xs text-ink sm:w-40"
              >
                {matchedConfig.categories.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat}
                  </option>
                ))}
              </select>
            ) : matchedConfig?.data_type === "numeric" ? (
              <TextInput
                aria-label="Score value"
                type="number"
                step="any"
                min={matchedConfig.min_value ?? undefined}
                max={matchedConfig.max_value ?? undefined}
                placeholder={
                  matchedConfig.min_value != null || matchedConfig.max_value != null
                    ? `${matchedConfig.min_value ?? "−∞"}–${matchedConfig.max_value ?? "∞"}`
                    : "numeric"
                }
                value={value}
                onChange={(e) => {
                  setValue(e.target.value);
                  setValidationError(null);
                }}
                className="mono w-28 min-w-0 shrink !text-xs sm:w-36"
              />
            ) : (
              <TextInput
                aria-label="Score value"
                placeholder="0.8 · true · label"
                value={value}
                onChange={(e) => {
                  setValue(e.target.value);
                  setValidationError(null);
                }}
                className="mono w-28 min-w-0 shrink !text-xs sm:w-36"
              />
            )}
          </div>
          {matchedConfig && (
            <p className="text-[11px] text-ink-muted">
              {matchedConfig.description ? `${matchedConfig.description} · ` : ""}
              {matchedConfig.data_type}
              {matchedConfig.data_type === "numeric" &&
                (matchedConfig.min_value != null || matchedConfig.max_value != null) &&
                ` (${matchedConfig.min_value ?? "−∞"} to ${matchedConfig.max_value ?? "∞"})`}
            </p>
          )}
          <TextInput
            aria-label="Comment"
            placeholder="Comment (optional)"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            className="!text-xs"
          />
          <div className="flex flex-wrap items-center gap-2">
            {matchedConfig?.data_type !== "boolean" && (
              <PrimaryButton type="submit" disabled={!canSubmit} className="!py-1 text-xs">
                {create.isPending ? "Saving…" : "Add score"}
              </PrimaryButton>
            )}
            {(!matchedConfig || matchedConfig.data_type === "boolean") && (
              <>
                <GhostButton
                  type="button"
                  className="!py-1 text-xs"
                  disabled={name.trim() === "" || create.isPending}
                  onClick={() => create.mutate(true)}
                >
                  Pass
                </GhostButton>
                <GhostButton
                  type="button"
                  className="!py-1 text-xs"
                  disabled={name.trim() === "" || create.isPending}
                  onClick={() => create.mutate(false)}
                >
                  Fail
                </GhostButton>
              </>
            )}
            {(validationError || create.isError) && (
              <span role="alert" className="text-xs text-critical">
                {validationError ?? (create.error as Error).message}
              </span>
            )}
          </div>
        </form>
      )}

      {evaluating && projectId && (
        <RunEvaluatorsModal
          projectId={projectId}
          tracePk={tracePk}
          spanPk={spanPk ?? null}
          onClose={() => setEvaluating(false)}
          onDone={refresh}
        />
      )}
    </div>
  );
}

function RunEvaluatorsModal({
  projectId,
  tracePk,
  spanPk,
  onClose,
  onDone,
}: {
  projectId: string;
  tracePk: string;
  spanPk: string | null;
  onClose: () => void;
  onDone: () => void;
}) {
  const evaluators = useQuery({
    queryKey: ["evaluators", projectId],
    queryFn: () => api.listEvaluators(projectId),
  });
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [targetSpan, setTargetSpan] = useState<boolean>(!!spanPk);
  const [results, setResults] = useState<EvalResult[] | null>(null);

  const run = useMutation({
    mutationFn: () =>
      api.evaluateTrace(tracePk, selectedIds, targetSpan && spanPk ? spanPk : null),
    onSuccess: (out) => {
      setResults(out);
      onDone();
    },
  });

  const toggleId = (id: string) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    );
  };

  return (
    <Modal title="Run evaluators" onClose={onClose}>
      <div className="flex flex-col gap-3">
        {evaluators.isLoading ? (
          <Spinner label="Loading evaluators…" />
        ) : evaluators.isError ? (
          <p role="alert" className="text-xs text-critical">
            {(evaluators.error as Error).message}
          </p>
        ) : (evaluators.data ?? []).length === 0 ? (
          <p className="text-xs text-ink-muted">
            No saved evaluators in this project yet. Create one on the Evaluators page first.
          </p>
        ) : (
          <>
            <p className="text-xs text-ink-muted">
              Select one or more evaluators to run and save scores on this{" "}
              {targetSpan && spanPk ? "span" : "trace"}.
            </p>
            {spanPk && (
              <div className="flex items-center gap-3 text-xs text-ink-secondary">
                <label className="flex items-center gap-1.5">
                  <input
                    type="radio"
                    name="eval-scope"
                    checked={targetSpan}
                    onChange={() => setTargetSpan(true)}
                  />
                  Selected span
                </label>
                <label className="flex items-center gap-1.5">
                  <input
                    type="radio"
                    name="eval-scope"
                    checked={!targetSpan}
                    onChange={() => setTargetSpan(false)}
                  />
                  Whole trace
                </label>
              </div>
            )}
            <div className="flex max-h-56 flex-col gap-1.5 overflow-y-auto rounded-lg border border-hairline bg-surface-2/50 p-2">
              {evaluators.data!.map((ev) => (
                <label
                  key={ev.id}
                  className="flex cursor-pointer items-center gap-2 rounded px-2 py-1 text-xs hover:bg-surface-2"
                >
                  <input
                    type="checkbox"
                    checked={selectedIds.includes(ev.id)}
                    onChange={() => toggleId(ev.id)}
                  />
                  <span className="mono font-medium text-ink">{ev.name}</span>
                  <span className="mono ml-auto text-[11px] text-ink-muted">{ev.template}</span>
                </label>
              ))}
            </div>

            {run.isError && (
              <p role="alert" className="text-xs text-critical">
                {(run.error as Error).message}
              </p>
            )}

            {results && (
              <div className="rounded-lg border border-hairline bg-page p-3">
                <p className="mono mb-2 text-[11px] text-ink-muted">Results</p>
                <ul className="flex flex-col gap-1.5">
                  {results.map((res, idx) => (
                    <li key={`${res.name ?? idx}`} className="text-xs">
                      <div className="flex items-center gap-2">
                        <span className="mono text-ink">{res.name ?? `Evaluator ${idx + 1}`}</span>
                        {res.error ? (
                          <span className="mono ml-auto text-critical">{res.error}</span>
                        ) : (
                          <span className={`mono ml-auto tabular-nums ${scoreTone(typeof res.value === "boolean" ? (res.value ? 1 : 0) : res.value)}`}>
                            {formatScore(res.value)}
                          </span>
                        )}
                      </div>
                      {res.comment && (
                        <p className="mt-0.5 text-[11px] text-ink-muted">{res.comment}</p>
                      )}
                      <ClaimBreakdown meta={res.metadata} compact />
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="flex items-center justify-end gap-2 pt-1">
              <GhostButton type="button" onClick={onClose}>
                Close
              </GhostButton>
              <PrimaryButton
                type="button"
                disabled={selectedIds.length === 0 || run.isPending}
                onClick={() => run.mutate()}
              >
                {run.isPending ? "Running…" : "Run selected"}
              </PrimaryButton>
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}
