"""CI/CD evaluation gate CLI for Agent Tracer.

Example::

    agent-tracer eval \\
        --module my_agent.app:run \\
        --dataset billing-questions \\
        --name pr-142 \\
        --server-evaluators correctness \\
        --baseline 00000000-0000-0000-0000-000000000001 \\
        --min-score correctness=0.85 \\
        --fail-on-regression \\
        --markdown-out eval-report.md
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from .api import ApiError
from .client import AgentTracer
from .experiments import ExperimentResult


def _load_callable(spec: str) -> Callable[..., Any]:
    """Import a callable specified as ``pkg.mod:attr`` (dotted attrs supported)."""
    if ":" not in spec:
        raise ValueError(f"Expected 'module.path:callable' format, got {spec!r}")
    mod_name, attr_path = spec.split(":", 1)
    if not mod_name or not attr_path:
        raise ValueError(f"Expected 'module.path:callable' format, got {spec!r}")
    cwd = os.getcwd()
    if cwd not in sys.path:
        sys.path.insert(0, cwd)
    module = importlib.import_module(mod_name)
    target: Any = module
    for part in attr_path.split("."):
        target = getattr(target, part)
    if not callable(target):
        raise TypeError(f"Resolved object {spec!r} is not callable")
    return target


def _parse_min_scores(raw_entries: Sequence[str] | None) -> dict[str, float]:
    thresholds: dict[str, float] = {}
    for entry in raw_entries or ():
        if "=" not in entry:
            raise ValueError(f"Invalid --min-score {entry!r}; expected name=value")
        name, val = entry.split("=", 1)
        name = name.strip()
        if not name:
            raise ValueError(f"Invalid --min-score {entry!r}; score name cannot be empty")
        try:
            thresholds[name] = float(val.strip())
        except ValueError as exc:
            raise ValueError(f"Invalid numeric threshold in --min-score {entry!r}") from exc
    return thresholds


def _flatten_list_args(raw: Sequence[str] | None) -> list[str]:
    out: list[str] = []
    for item in raw or ():
        for part in item.split(","):
            cleaned = part.strip()
            if cleaned:
                out.append(cleaned)
    return out


def _load_dataset_arg(dataset_arg: str) -> Any:
    """Pass server dataset names through; load local .json/.jsonl files inline if present."""
    path = Path(dataset_arg)
    if path.suffix.lower() in (".json", ".jsonl") and path.is_file():
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".json":
            data = json.loads(text)
            if not isinstance(data, list):
                raise ValueError(f"Local JSON dataset {dataset_arg!r} must contain a JSON list")
            return data
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    return dataset_arg


def _fmt_num(val: float | None, *, signed: bool = False) -> str:
    if val is None:
        return "—"
    return f"{val:+.4f}" if signed else f"{val:.4f}"


def evaluate_gate(
    result: ExperimentResult,
    *,
    comparison: dict[str, Any] | None,
    min_scores: dict[str, float],
    fail_on_regression: bool,
) -> tuple[bool, list[str], str]:
    """Check regression and min-score thresholds and render a Markdown summary."""
    failures: list[str] = []
    if result.status == "failed":
        failures.append(f"Experiment {result.name!r} ended with status 'failed'.")

    score_names = sorted(
        set(result.scores.keys())
        | set(min_scores.keys())
        | (set((comparison or {}).get("scores", {}).keys()) if comparison else set())
    )

    lines = [
        f"## Agent Tracer Eval: `{result.name}`",
        "",
        (
            f"- **Experiment ID:** `{result.id}`"
            f" · **Status:** `{result.status}`"
            f" · **Items:** {len(result.items)}"
            f" · **Errors:** {result.error_count}"
        ),
        f"- **Link:** {result.url}",
        "",
    ]

    coverage = (comparison or {}).get("coverage", {}).get(result.id)
    if coverage:
        lines.append(
            "- Cases: " + ", ".join(f"{count} {label}" for label, count in coverage.items())
        )
    has_pairs = (
        coverage["scored"] > 0
        if coverage
        else any(
            entry.get("experiment_id") == result.id
            and entry.get("paired", int(entry.get("delta") is not None)) > 0
            for entries in (comparison or {}).get("scores", {}).values()
            for entry in entries
        )
    )
    inconclusive = fail_on_regression and not has_pairs
    if inconclusive:
        reason = (
            "baseline unavailable"
            if (comparison or {}).get("missing")
            else "no comparable scored cases"
        )
        failures.append(f"Regression gate inconclusive: {reason}.")
    if comparison is not None:
        baseline_id = comparison.get("baseline_id", "")
        comp_scores = comparison.get("scores") or {}
        lines.append(f"Baseline `{baseline_id}`")
        lines.append("")
        lines.append(
            "| Score | Mean | Baseline | Delta | Paired | Improved / Regressed | 95% CI | Status |"
        )
        lines.append("| --- | ---: | ---: | ---: | ---: | :---: | :---: | :---: |")

        for name in score_names:
            entries = comp_scores.get(name) or []
            base_entry = next((e for e in entries if e.get("experiment_id") == baseline_id), None)
            cand_entry = next((e for e in entries if e.get("experiment_id") == result.id), None)
            mean = cand_entry.get("mean") if cand_entry is not None else result.scores.get(name)
            base_mean = base_entry.get("mean") if base_entry is not None else None
            delta = cand_entry.get("delta") if cand_entry is not None else None
            improved = cand_entry.get("improved") if cand_entry is not None else None
            regressed = cand_entry.get("regressed") if cand_entry is not None else None
            ci_low = cand_entry.get("ci_low") if cand_entry is not None else None
            ci_high = cand_entry.get("ci_high") if cand_entry is not None else None

            row_reasons: list[str] = []
            if fail_on_regression and ci_high is not None and ci_high < 0:
                msg = (
                    f"Score '{name}' regressed significantly "
                    f"(delta={_fmt_num(delta, signed=True)}, 95% CI=[{ci_low:.4f}, {ci_high:.4f}])"
                )
                failures.append(msg)
                row_reasons.append("REGRESSION")

            if name in min_scores:
                threshold = min_scores[name]
                if mean is None or mean < threshold:
                    msg = (
                        f"Score '{name}' below minimum threshold "
                        f"({_fmt_num(mean)} < {threshold:.4f})"
                    )
                    failures.append(msg)
                    row_reasons.append(f"< {threshold:.4f}")

            ir_cell = (
                f"+{improved} / -{regressed}"
                if improved is not None and regressed is not None
                else "—"
            )
            ci_cell = (
                f"[{ci_low:+.4f}, {ci_high:+.4f}]"
                if ci_low is not None and ci_high is not None
                else "—"
            )
            status_cell = "FAIL (" + ", ".join(row_reasons) + ")" if row_reasons else "PASS"
            if fail_on_regression and delta is None and not row_reasons:
                status_cell = "INCONCLUSIVE"
            lines.append(
                f"| `{name}` | {_fmt_num(mean)} | {_fmt_num(base_mean)} "
                f"| {_fmt_num(delta, signed=True)} | "
                f"{(cand_entry or {}).get('paired', '—')} | {ir_cell} | {ci_cell} | {status_cell} |"
            )
    else:
        lines.append("| Score | Mean | Min Threshold | Status |")
        lines.append("| --- | ---: | ---: | :---: |")
        for name in score_names:
            mean = result.scores.get(name)
            threshold = min_scores.get(name)
            status_cell = "PASS"
            if threshold is not None and (mean is None or mean < threshold):
                failures.append(
                    f"Score '{name}' below minimum threshold ({_fmt_num(mean)} < {threshold:.4f})"
                )
                status_cell = f"FAIL (< {threshold:.4f})"
            lines.append(f"| `{name}` | {_fmt_num(mean)} | {_fmt_num(threshold)} | {status_cell} |")

    if not score_names:
        lines.append("| *(no scores)* | — | — | — |")

    lines.append("")
    if failures:
        lines.append("### Gate Inconclusive" if inconclusive else "### Gate Failed")
        for f in failures:
            lines.append(f"- {f}")
    else:
        lines.append("### Gate Passed")

    return (len(failures) == 0), failures, "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-tracer",
        description="Agent Tracer command-line interface.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    ev = sub.add_parser("eval", help="Run an experiment and enforce CI/CD quality gates.")
    ev.add_argument(
        "--module",
        required=True,
        help="Target callable in 'pkg.mod:fn' format.",
    )
    ev.add_argument(
        "--dataset",
        required=True,
        help="Dataset name on the Agent Tracer server (or local .json/.jsonl file).",
    )
    ev.add_argument(
        "--name",
        default=None,
        help="Experiment run name (defaults to dataset name).",
    )
    ev.add_argument(
        "--evaluators",
        nargs="+",
        action="extend",
        default=[],
        help="Local evaluator callables in 'pkg.mod:fn' format.",
    )
    ev.add_argument(
        "--server-evaluators",
        nargs="+",
        action="extend",
        default=[],
        help="Names of evaluators configured on the Agent Tracer server.",
    )
    ev.add_argument(
        "--baseline",
        default=None,
        help="Baseline experiment ID or 'approved' for this dataset.",
    )
    ev.add_argument(
        "--min-score",
        action="append",
        default=[],
        help="Repeatable minimum score threshold in 'name=0.8' format.",
    )
    ev.add_argument(
        "--fail-on-regression",
        action="store_true",
        help="Exit 1 if any score regresses significantly (95%% CI upper bound < 0).",
    )
    ev.add_argument(
        "--markdown-out",
        default=None,
        help="Write the Markdown summary report to this file path.",
    )
    ev.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="Maximum concurrent task invocations (default: 4).",
    )
    ev.add_argument("--base-url", default=None, help="Override AGENT_TRACER_BASE_URL.")
    ev.add_argument("--api-key", default=None, help="Override AGENT_TRACER_API_KEY.")
    ev.add_argument("--ui-url", default=None, help="Override AGENT_TRACER_UI_URL.")
    return parser


def _run_eval(
    args: argparse.Namespace,
    *,
    tracer_factory: Callable[..., AgentTracer] | None = None,
) -> int:
    task = _load_callable(args.module)
    local_evals = [_load_callable(spec) for spec in _flatten_list_args(args.evaluators)]
    server_evals = _flatten_list_args(args.server_evaluators)
    min_scores = _parse_min_scores(args.min_score)
    dataset = _load_dataset_arg(args.dataset)
    run_name = args.name or Path(args.dataset).stem

    factory = tracer_factory or AgentTracer
    tracer = factory(
        api_key=args.api_key,
        base_url=args.base_url,
        ui_base_url=args.ui_url,
    )
    try:
        result = tracer.experiment(
            run_name,
            dataset=dataset,
            task=task,
            evaluators=local_evals,
            server_evaluators=server_evals,
            concurrency=args.concurrency,
        )
        comparison: dict[str, Any] | None = None
        if args.baseline:
            try:
                comparison = tracer._api.get(
                    "/v1/experiments/compare",
                    ids=f"{args.baseline},{result.id}",
                )
            except ApiError as exc:
                if exc.status_code != 404 or not args.fail_on_regression:
                    raise
                comparison = {"baseline_id": args.baseline, "missing": True}
    finally:
        tracer.shutdown()

    passed, _failures, markdown = evaluate_gate(
        result,
        comparison=comparison,
        min_scores=min_scores,
        fail_on_regression=args.fail_on_regression,
    )
    sys.stdout.write(markdown)
    if args.markdown_out:
        out_path = Path(args.markdown_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(markdown, encoding="utf-8")
    return 0 if passed else 1


def main(
    argv: Sequence[str] | None = None,
    *,
    tracer_factory: Callable[..., AgentTracer] | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "eval":
        try:
            return _run_eval(args, tracer_factory=tracer_factory)
        except (ApiError, ValueError, TypeError, ImportError, AttributeError) as exc:
            sys.stderr.write(f"agent-tracer eval error: {exc}\n")
            return 2
    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
