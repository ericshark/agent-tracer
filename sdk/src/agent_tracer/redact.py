"""Client-side PII and secret redaction for telemetry payloads.

Redaction runs in the host application process before spans, traces, or scores
leave the machine. Pass ``redact=True`` to :class:`AgentTracer` to enable
:func:`default_redactor`, or pass any custom ``Callable[[Any], Any]``.
"""

from __future__ import annotations

import re
from typing import Any

REDACTED = "[REDACTED]"

# Order matters: match specific token/key prefixes before generic patterns.
_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}")
_API_KEY_RE = re.compile(
    r"(?:"
    r"sk-ant-[A-Za-z0-9_-]{8,}"
    r"|sk-(?:proj-|svcacct-|live-|test-)?[A-Za-z0-9_-]{16,}"
    r"|\bat_[A-Za-z0-9_-]{8,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r")"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
# 13-19 digits with optional single space or dash separators (validated via Luhn).
_CC_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = ord(ch) - 48
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _replace_credit_card(match: re.Match[str]) -> str:
    raw = match.group(0)
    digits = raw.replace(" ", "").replace("-", "")
    if _luhn_valid(digits):
        return REDACTED
    return raw


def redact_string(text: str) -> str:
    """Scrub secrets and PII patterns from a single string."""
    if not text:
        return text
    text = _BEARER_RE.sub(r"\1" + REDACTED, text)
    text = _API_KEY_RE.sub(REDACTED, text)
    text = _EMAIL_RE.sub(REDACTED, text)
    text = _SSN_RE.sub(REDACTED, text)
    text = _CC_CANDIDATE_RE.sub(_replace_credit_card, text)
    return text


def default_redactor(value: Any, *, _depth: int = 0) -> Any:
    """Recursively scrub Bearer tokens, API keys, emails, SSNs, and credit cards."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return redact_string(value)
    if _depth >= 64:
        return REDACTED
    if isinstance(value, dict):
        return {k: default_redactor(v, _depth=_depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [default_redactor(item, _depth=_depth + 1) for item in value]
    if isinstance(value, tuple):
        return [default_redactor(item, _depth=_depth + 1) for item in value]
    return value


__all__ = ["REDACTED", "default_redactor", "redact_string"]
