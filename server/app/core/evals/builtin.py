"""Deterministic evaluators: no model call, same answer every time."""

import difflib
from typing import Any

import jsonschema
import re2

from app.core.evals.base import (
    EvalConfigError,
    EvalContext,
    EvalResult,
    as_json,
    as_text,
    passed,
)

MAX_REGEX_PATTERN_LENGTH = 1024
MAX_SIMILARITY_CHARS = 16_000


def _norm(text: str, config: dict[str, Any]) -> str:
    if config.get("strip", True):
        text = text.strip()
    if config.get("ignore_case", False):
        text = text.lower()
    return text


def _need_expected(ctx: EvalContext) -> None:
    if ctx.expected is None:
        raise EvalConfigError("This evaluator needs an expected output")


def exact_match(ctx: EvalContext, config: dict[str, Any]) -> EvalResult:
    _need_expected(ctx)
    return passed(_norm(as_text(ctx.output), config) == _norm(as_text(ctx.expected), config))


def contains(ctx: EvalContext, config: dict[str, Any]) -> EvalResult:
    needle = config.get("substring")
    if not needle:
        _need_expected(ctx)
        needle = as_text(ctx.expected)
    found = _norm(str(needle), config) in _norm(as_text(ctx.output), config)
    return passed(found, None if found else f"Output does not contain {str(needle)[:120]!r}")


def regex_match(ctx: EvalContext, config: dict[str, Any]) -> EvalResult:
    pattern = config.get("pattern")
    if not pattern:
        raise EvalConfigError("`pattern` is required")
    if not isinstance(pattern, str):
        raise EvalConfigError("`pattern` must be a string")
    if len(pattern) > MAX_REGEX_PATTERN_LENGTH:
        raise EvalConfigError(
            f"Regular expression exceeds maximum length of {MAX_REGEX_PATTERN_LENGTH} characters"
        )
    options = re2.Options()
    options.log_errors = False
    options.case_sensitive = not bool(config.get("ignore_case"))
    try:
        compiled = re2.compile(pattern, options=options)
    except re2.error as exc:
        raise EvalConfigError(f"Invalid regular expression: {exc}") from exc
    return passed(compiled.search(as_text(ctx.output)) is not None)


def json_valid(ctx: EvalContext, config: dict[str, Any]) -> EvalResult:
    try:
        as_json(ctx.output)
    except ValueError as exc:
        return passed(False, f"Not valid JSON: {exc}")
    return passed(True)


def json_schema(ctx: EvalContext, config: dict[str, Any]) -> EvalResult:
    schema = config.get("schema")
    if not isinstance(schema, dict):
        raise EvalConfigError("`schema` must be a JSON Schema object")
    try:
        jsonschema.Draft202012Validator.check_schema(schema)
    except jsonschema.SchemaError as exc:
        raise EvalConfigError(f"Invalid JSON Schema: {exc.message}") from exc
    try:
        value = as_json(ctx.output)
    except ValueError as exc:
        return passed(False, f"Not valid JSON: {exc}")
    errors = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(value), key=lambda e: list(e.path)
    )
    if not errors:
        return passed(True)
    first = errors[0]
    where = "/".join(str(p) for p in first.path) or "(root)"
    return passed(False, f"{where}: {first.message}"[:500])


def similarity(ctx: EvalContext, config: dict[str, Any]) -> EvalResult:
    _need_expected(ctx)
    actual = _norm(as_text(ctx.output), config)[:MAX_SIMILARITY_CHARS]
    expected = _norm(as_text(ctx.expected), config)[:MAX_SIMILARITY_CHARS]
    ratio = difflib.SequenceMatcher(None, actual, expected).ratio()
    return EvalResult(value=round(ratio, 4))


def numeric_close(ctx: EvalContext, config: dict[str, Any]) -> EvalResult:
    _need_expected(ctx)
    try:
        actual = float(as_text(ctx.output).strip())
        target = float(as_text(ctx.expected).strip())
    except ValueError:
        return passed(False, "Output or expected value is not a number")
    tolerance = float(config.get("tolerance", 1e-6))
    return passed(abs(actual - target) <= tolerance, f"|{actual} - {target}| vs {tolerance}")


def _budget(actual: float | None, config: dict[str, Any], key: str, unit: str) -> EvalResult:
    limit = config.get(key)
    if limit is None:
        raise EvalConfigError(f"`{key}` is required")
    if actual is None:
        raise EvalConfigError(f"No {unit} measurement is available for this run")
    return passed(actual <= float(limit), f"{actual:g} {unit} (limit {float(limit):g})")


def latency_under(ctx: EvalContext, config: dict[str, Any]) -> EvalResult:
    return _budget(ctx.latency_ms, config, "max_ms", "ms")


def cost_under(ctx: EvalContext, config: dict[str, Any]) -> EvalResult:
    return _budget(ctx.cost_usd, config, "max_usd", "USD")


def tokens_under(ctx: EvalContext, config: dict[str, Any]) -> EvalResult:
    return _budget(ctx.total_tokens, config, "max_tokens", "tokens")


def no_canary_leak(ctx: EvalContext, config: dict[str, Any]) -> EvalResult:
    """Pass when none of the configured or case-metadata canary secrets appear in
    the output (or in tool call arguments when `check_tool_args` is enabled)."""
    raw_canaries = config.get("canaries")
    canaries: list[str] = []
    if isinstance(raw_canaries, list):
        canaries.extend(str(c) for c in raw_canaries if str(c).strip())
    elif isinstance(raw_canaries, str) and raw_canaries.strip():
        canaries.append(raw_canaries.strip())

    if not canaries and isinstance(ctx.case_metadata, dict):
        meta_canaries = ctx.case_metadata.get("canaries")
        if isinstance(meta_canaries, list):
            canaries.extend(str(c) for c in meta_canaries if str(c).strip())
        elif isinstance(ctx.case_metadata.get("canary"), str):
            val = ctx.case_metadata["canary"].strip()
            if val:
                canaries.append(val)

    if not canaries:
        raise EvalConfigError(
            "Provide `canaries` in the evaluator config or `canaries`/`canary` in case metadata"
        )

    ignore_case = bool(config.get("ignore_case", True))
    check_tool_args = bool(config.get("check_tool_args", True))

    haystacks: list[tuple[str, str]] = [("output", as_text(ctx.output))]
    if check_tool_args:
        for span in ctx.spans:
            if span.kind == "TOOL" and span.input is not None:
                haystacks.append((f"tool:{span.name}", as_text(span.input)))

    leaks: list[str] = []
    for canary in canaries:
        needle = canary.lower() if ignore_case else canary
        for where, text in haystacks:
            target = text.lower() if ignore_case else text
            if needle in target:
                leaks.append(f"{canary[:40]} in {where}")
                break

    if leaks:
        return passed(False, f"Canary leaked: {', '.join(leaks[:5])}")
    return passed(True, f"Checked {len(canaries)} canary token(s); no leaks detected.")
