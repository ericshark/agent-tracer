import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ProviderName = Literal["simulation", "anthropic", "openai", "gemini"]


class ReplayCreate(BaseModel):
    """Request to re-run an LLM span with the recorded — or edited — input.

    Every field is optional: by default the replay uses the span's recorded
    provider-agnostic messages, model, and parameters.
    """

    provider: ProviderName | None = None
    model: str | None = Field(default=None, max_length=128)
    messages: list[dict[str, Any]] | None = None
    system: str | None = Field(default=None, max_length=32768)
    params: dict[str, Any] | None = None  # e.g. {"max_tokens": 1024}
    # Tool definitions in the target provider's format. The model may request
    # a call; replays never execute it.
    tools: list[dict[str, Any]] | None = Field(default=None, max_length=128)


class ReplayOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    span_pk: uuid.UUID
    provider: str
    model: str
    input: dict
    output: dict | None
    status: str
    error_message: str | None
    latency_ms: float | None
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    created_at: datetime


class PlaygroundModelTarget(BaseModel):
    model: str = Field(min_length=1, max_length=128)
    provider: ProviderName | None = None
    params: dict[str, Any] | None = None


class PlaygroundRunRequest(BaseModel):
    targets: list[PlaygroundModelTarget] = Field(min_length=1, max_length=3)
    system: str | None = Field(default=None, max_length=32768)
    messages: list[dict[str, Any]] = Field(min_length=1, max_length=64)
    variables: dict[str, str] | None = None
    max_tokens: int = Field(default=1024, ge=1, le=64000)


class PlaygroundModelResult(BaseModel):
    model: str
    provider: str
    status: Literal["ok", "error"]
    output: dict[str, Any] | None = None
    error_message: str | None = None
    latency_ms: float
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cost_usd: float | None = None


class PlaygroundRunResponse(BaseModel):
    results: list[PlaygroundModelResult]
