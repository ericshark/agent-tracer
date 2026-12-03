import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.schemas.traces import TraceSummary


class SessionSummary(BaseModel):
    session_id: str
    trace_count: int
    error_count: int
    first_started_at: datetime
    last_started_at: datetime
    total_duration_ms: float
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float
    user_id: str | None = None
    latest_trace_name: str


class SessionListResponse(BaseModel):
    items: list[SessionSummary]
    total: int
    limit: int
    offset: int


class SessionTurnOut(TraceSummary):
    root_span_id: uuid.UUID | None = None
    root_input: Any = None
    root_output: Any = None


class SessionDetail(BaseModel):
    session_id: str
    trace_count: int
    error_count: int
    first_started_at: datetime
    last_started_at: datetime
    total_duration_ms: float
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float
    user_id: str | None = None
    traces: list[SessionTurnOut]


class UserAnalyticsItem(BaseModel):
    user_id: str
    trace_count: int
    session_count: int
    error_count: int
    error_rate: float
    total_input_tokens: int
    total_output_tokens: int
    total_tokens: int
    total_cost_usd: float
    first_seen_at: datetime
    last_seen_at: datetime


class UserAnalyticsListResponse(BaseModel):
    items: list[UserAnalyticsItem]
    total: int
    limit: int
    offset: int
