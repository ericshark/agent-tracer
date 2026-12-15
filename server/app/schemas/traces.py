import uuid
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_PATCH_CHARS = 64 * 1024


def _validate_safe_diff_url(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host:
        return text
    if parsed.scheme == "http" and host in {"localhost", "127.0.0.1"}:
        return text
    raise ValueError("diff_url must be an https:// URL (or http://localhost)")


class TraceGitInfo(BaseModel):
    """Source branch and patch link attached to a coding-agent run."""

    branch: str | None = Field(default=None, max_length=255)
    base_branch: str | None = Field(default=None, max_length=255)
    commit_sha: str | None = Field(default=None, max_length=64)
    diff_url: str | None = Field(default=None, max_length=2048)
    patch: str | None = None
    files_changed: int | None = Field(default=None, ge=0)
    additions: int | None = Field(default=None, ge=0)
    deletions: int | None = Field(default=None, ge=0)

    @field_validator("diff_url")
    @classmethod
    def check_diff_url(cls, v: str | None) -> str | None:
        return _validate_safe_diff_url(v)

    @field_validator("patch", mode="before")
    @classmethod
    def cap_patch(cls, v: Any) -> str | None:
        if v is None:
            return None
        text = str(v)
        if len(text) > MAX_PATCH_CHARS:
            return text[:MAX_PATCH_CHARS] + "\n…[patch truncated]"
        return text


class TraceTestResults(BaseModel):
    """Structured test suite outcome attached to a trace."""

    status: Literal["passed", "failed", "error"]
    passed: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    skipped: int = Field(default=0, ge=0)
    duration_ms: float | None = Field(default=None, ge=0)
    coverage_pct: float | None = Field(default=None, ge=0, le=100)
    failed_tests: list[str] = Field(default_factory=list, max_length=200)
    command: str | None = Field(default=None, max_length=512)

    @field_validator("failed_tests", mode="before")
    @classmethod
    def clean_failed_tests(cls, v: Any) -> list[str]:
        if not v:
            return []
        if not isinstance(v, list):
            return [str(v)[:500]]
        return [str(item)[:500] for item in v[:200]]


class TraceSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    trace_id: str
    name: str
    status: str
    session_id: str | None
    started_at: datetime
    ended_at: datetime | None
    duration_ms: float | None
    span_count: int
    error_count: int
    llm_call_count: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    meta: dict | None = None
    user_id: str | None = None
    tags: list[str] | None = None
    environment: str | None = None
    release: str | None = None
    # Structured coding-agent run outcome (parsed from trace.meta when present)
    git: TraceGitInfo | None = None
    test_results: TraceTestResults | None = None
    # score name → mean value (or latest label); filled by list/detail endpoints
    scores: dict[str, float | str] | None = None

    @model_validator(mode="after")
    def populate_run_outcome(self) -> "TraceSummary":
        if not isinstance(self.meta, dict):
            return self
        if self.git is None and isinstance(self.meta.get("git"), dict):
            try:
                self.git = TraceGitInfo.model_validate(self.meta["git"])
            except Exception:
                self.git = None
        if self.test_results is None and isinstance(self.meta.get("test_results"), dict):
            try:
                self.test_results = TraceTestResults.model_validate(self.meta["test_results"])
            except Exception:
                self.test_results = None
        return self


class SpanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    span_id: str
    parent_span_id: str | None
    name: str
    kind: str
    status: str
    started_at: datetime
    ended_at: datetime | None
    duration_ms: float | None
    input: Any
    output: Any
    attributes: dict | None
    events: list | None
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    reasoning_tokens: int | None = None
    ttft_ms: float | None = None
    cost_usd: float | None
    error_type: str | None
    error_message: str | None
    error_stacktrace: str | None


class TraceDetail(TraceSummary):
    spans: list[SpanOut]


class TraceListResponse(BaseModel):
    items: list[TraceSummary]
    total: int
    limit: int
    offset: int
    # Opaque composite (started_at, id) cursor; pass as `before` to fetch the next page.
    next_cursor: str | None = None


class StatsBucket(BaseModel):
    bucket_start: datetime
    trace_count: int
    error_count: int
    avg_duration_ms: float | None
    total_tokens: int
    cost_usd: float


class ProjectStats(BaseModel):
    window_hours: int
    trace_count: int
    error_count: int
    error_rate: float
    avg_duration_ms: float | None
    p95_duration_ms: float | None
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float
    buckets: list[StatsBucket]
