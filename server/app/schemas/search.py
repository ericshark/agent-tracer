import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SpanSearchHit(BaseModel):
    span_pk: uuid.UUID
    span_id: str
    trace_pk: uuid.UUID
    trace_id: str
    trace_name: str
    name: str
    kind: str
    status: str
    model: str | None
    started_at: datetime
    duration_ms: float | None
    snippet: str


class SpanSearchResponse(BaseModel):
    query: str
    items: list[SpanSearchHit]
    total: int


class SavedViewCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    filters: dict[str, Any] = Field(default_factory=dict)


class SavedViewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    created_by: uuid.UUID | None
    name: str
    filters: dict[str, Any]
    created_at: datetime
