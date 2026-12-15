import { useState } from "react";

import { formatCost, formatDuration, formatTokens } from "../lib/format";
import type { TraceGitInfo, TraceSummary, TraceTestResults } from "../lib/types";
import { CopyButton, GhostButton, Modal } from "./ui";

const TEST_TONE: Record<TraceTestResults["status"], string> = {
  passed: "border-good/45 bg-good/10 text-good",
  failed: "border-critical/45 bg-critical/10 text-critical",
  error: "border-critical/45 bg-critical/10 text-critical",
};

const TEST_GLYPH: Record<TraceTestResults["status"], string> = {
  passed: "✓",
  failed: "✕",
  error: "!",
};

function isSafeDiffUrl(url: string | null | undefined): url is string {
  if (!url) return false;
  try {
    const parsed = new URL(url);
    return (
      parsed.protocol === "https:" ||
      (parsed.protocol === "http:" &&
        (parsed.hostname === "localhost" || parsed.hostname === "127.0.0.1"))
    );
  } catch {
    return false;
  }
}

export function TestResultsBadge({
  results,
  compact = false,
}: {
  results: TraceTestResults;
  compact?: boolean;
}) {
  const summary =
    results.status === "passed"
      ? `${results.passed} passed`
      : results.failed > 0
        ? `${results.failed} failed${results.passed ? ` · ${results.passed} passed` : ""}`
        : results.status;
  return (
    <span
      className={`mono inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10.5px] font-medium tabular-nums ${TEST_TONE[results.status]}`}
      title={
        results.failed_tests?.length
          ? `Failed: ${results.failed_tests.slice(0, 5).join(", ")}`
          : `Tests ${results.status}: ${results.passed} passed, ${results.failed} failed, ${results.skipped} skipped`
      }
    >
      <span aria-hidden>{TEST_GLYPH[results.status]}</span>
      <span>{compact ? summary : `Tests: ${summary}`}</span>
      {!compact && results.skipped > 0 && (
        <span className="text-ink-muted">· {results.skipped} skipped</span>
      )}
      {results.coverage_pct != null && (
        <span className="opacity-85">· {results.coverage_pct.toFixed(1)}% cov</span>
      )}
    </span>
  );
}

export function PatchModal({
  title,
  git,
  onClose,
}: {
  title: string;
  git: TraceGitInfo;
  onClose: () => void;
}) {
  const patch = git.patch ?? "";
  const lines = patch.split("\n");
  return (
    <Modal title={title} onClose={onClose} wide>
      <div className="flex flex-col gap-3">
        <div className="mono flex flex-wrap items-center gap-2 text-xs text-ink-muted">
          {git.branch && (
            <span className="rounded border border-hairline bg-surface-2 px-2 py-0.5 text-ink">
              {git.branch}
            </span>
          )}
          {git.base_branch && <span>← {git.base_branch}</span>}
          {git.commit_sha && <span>{git.commit_sha.slice(0, 12)}</span>}
          {git.files_changed != null && (
            <span>
              {git.files_changed} file{git.files_changed === 1 ? "" : "s"}
            </span>
          )}
          {git.additions != null && <span className="text-good">+{git.additions}</span>}
          {git.deletions != null && <span className="text-critical">-{git.deletions}</span>}
          <div className="ml-auto flex items-center gap-2">
            {isSafeDiffUrl(git.diff_url) && (
              <a
                href={git.diff_url}
                target="_blank"
                rel="noopener noreferrer"
                className="text-accent hover:underline"
              >
                Open external diff ↗
              </a>
            )}
            <CopyButton text={patch} label="Copy patch" />
          </div>
        </div>
        <pre className="mono panel-scroll max-h-[60vh] overflow-auto rounded-lg border border-hairline bg-page p-3 text-[11px] leading-relaxed">
          {lines.map((line, idx) => {
            const cls =
              line.startsWith("+") && !line.startsWith("+++")
                ? "bg-good/10 text-good"
                : line.startsWith("-") && !line.startsWith("---")
                  ? "bg-critical/10 text-critical"
                  : line.startsWith("@@")
                    ? "text-info"
                    : line.startsWith("diff ") || line.startsWith("+++") || line.startsWith("---")
                      ? "font-medium text-ink"
                      : "text-ink-secondary";
            return (
              <div key={idx} className={`px-1 ${cls}`}>
                {line || " "}
              </div>
            );
          })}
        </pre>
      </div>
    </Modal>
  );
}

/** Shows attached test results and Git branch/patch links for a trace (TraceDetail & ComparePage). */
export function RunOutcomeSection({
  traceName,
  git,
  testResults,
  compact = false,
}: {
  traceName: string;
  git?: TraceGitInfo | null;
  testResults?: TraceTestResults | null;
  compact?: boolean;
}) {
  const [viewingPatch, setViewingPatch] = useState(false);

  if (!git && !testResults) return null;

  const hasDiffUrl = isSafeDiffUrl(git?.diff_url);
  const hasPatch = Boolean(git?.patch);

  return (
    <div
      className={
        compact
          ? "mt-3 flex flex-col gap-2 border-t border-hairline pt-3"
          : "card mb-5 flex flex-col gap-2.5 px-4 py-3"
      }
    >
      <div className="flex flex-wrap items-center gap-2">
        {testResults && <TestResultsBadge results={testResults} />}
        {git?.branch && (
          <span
            className="mono inline-flex max-w-full items-center gap-1.5 rounded-md border border-hairline bg-surface-2 px-2 py-0.5 text-[11px] text-ink"
            title={`Branch ${git.branch}${git.commit_sha ? ` (${git.commit_sha})` : ""}`}
          >
            <span className="text-ink-muted">branch</span>
            <span className="truncate">{git.branch}</span>
            {git.commit_sha && (
              <span className="text-ink-muted">{git.commit_sha.slice(0, 7)}</span>
            )}
          </span>
        )}
        {git && (git.files_changed != null || git.additions != null || git.deletions != null) && (
          <span className="mono inline-flex items-center gap-1.5 text-[11px] text-ink-muted tabular-nums">
            {git.files_changed != null && (
              <span>
                {git.files_changed} file{git.files_changed === 1 ? "" : "s"}
              </span>
            )}
            {git.additions != null && <span className="text-good">+{git.additions}</span>}
            {git.deletions != null && <span className="text-critical">-{git.deletions}</span>}
          </span>
        )}
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {hasPatch && (
            <GhostButton
              type="button"
              onClick={() => setViewingPatch(true)}
              className="!px-2.5 !py-1 text-xs"
            >
              View patch
            </GhostButton>
          )}
          {hasDiffUrl && (
            <a
              href={git!.diff_url!}
              target="_blank"
              rel="noopener noreferrer"
              className="mono rounded-md border border-hairline px-2.5 py-1 text-xs text-accent transition-colors hover:bg-surface-2"
            >
              Open diff ↗
            </a>
          )}
        </div>
      </div>

      {testResults && (testResults.command || (testResults.failed_tests && testResults.failed_tests.length > 0)) && (
        <div className="flex flex-col gap-1 text-xs">
          {testResults.command && (
            <p className="mono truncate text-[11px] text-ink-muted" title={testResults.command}>
              $ {testResults.command}
              {testResults.duration_ms != null && ` (${formatDuration(testResults.duration_ms)})`}
            </p>
          )}
          {testResults.failed_tests && testResults.failed_tests.length > 0 && (
            <details className="text-xs">
              <summary className="mono cursor-pointer text-[11px] text-critical">
                {testResults.failed_tests.length} failing test
                {testResults.failed_tests.length === 1 ? "" : "s"}
              </summary>
              <ul className="mono mt-1.5 flex flex-col gap-1 rounded-lg border border-critical/25 bg-critical/5 px-3 py-2 text-[11px] text-critical">
                {testResults.failed_tests.map((testName, idx) => (
                  <li key={idx} className="break-all">
                    ✕ {testName}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      )}

      {viewingPatch && git && (
        <PatchModal
          title={`Patch — ${traceName}`}
          git={git}
          onClose={() => setViewingPatch(false)}
        />
      )}
    </div>
  );
}

/** Side-by-side coding-agent verdict bar shown on ComparePage when runs carry test or git info. */
export function DuelSummaryBar({ base, other }: { base: TraceSummary; other: TraceSummary }) {
  const hasTests = Boolean(base.test_results || other.test_results);
  const hasGit = Boolean(base.git || other.git);
  if (!hasTests && !hasGit) return null;

  const baseTokens = base.input_tokens + base.output_tokens;
  const otherTokens = other.input_tokens + other.output_tokens;
  const durationDelta =
    base.duration_ms != null && other.duration_ms != null
      ? other.duration_ms - base.duration_ms
      : null;
  const costDelta = other.cost_usd - base.cost_usd;
  const covDelta =
    base.test_results?.coverage_pct != null && other.test_results?.coverage_pct != null
      ? other.test_results.coverage_pct - base.test_results.coverage_pct
      : null;

  let verdict: { text: string; tone: string } | null = null;
  if (base.test_results && other.test_results) {
    if (other.test_results.status === "passed" && base.test_results.status !== "passed") {
      verdict = { text: `${other.name} fixed failing tests`, tone: "text-good" };
    } else if (base.test_results.status === "passed" && other.test_results.status !== "passed") {
      verdict = { text: `${other.name} regressed tests`, tone: "text-critical" };
    } else if (base.test_results.status === "passed" && other.test_results.status === "passed") {
      verdict = { text: "Both runs pass tests", tone: "text-good" };
    } else {
      verdict = { text: "Both runs have failing tests", tone: "text-warning" };
    }
  }

  return (
    <div className="card mb-4 flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 text-xs">
      <span className="mono text-[11px] tracking-wide text-ink-muted uppercase">Run outcome</span>
      {verdict && <span className={`font-medium ${verdict.tone}`}>{verdict.text}</span>}
      {covDelta != null && Math.abs(covDelta) >= 0.05 && (
        <span className={`mono tabular-nums ${covDelta > 0 ? "text-good" : "text-critical"}`}>
          {covDelta > 0 ? "+" : ""}
          {covDelta.toFixed(1)}% cov
        </span>
      )}
      {durationDelta != null && Math.abs(durationDelta) >= 1 && (
        <span className="mono text-ink-secondary tabular-nums">
          {durationDelta > 0 ? "+" : "-"}
          {formatDuration(Math.abs(durationDelta))}
        </span>
      )}
      {otherTokens !== baseTokens && (
        <span className="mono text-ink-secondary tabular-nums">
          {otherTokens > baseTokens ? "+" : "-"}
          {formatTokens(Math.abs(otherTokens - baseTokens))} tok
        </span>
      )}
      {Math.abs(costDelta) >= 1e-6 && (
        <span className="mono text-ink-secondary tabular-nums">
          {costDelta > 0 ? "+" : "-"}
          {formatCost(Math.abs(costDelta))}
        </span>
      )}
    </div>
  );
}
