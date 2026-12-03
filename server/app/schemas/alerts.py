import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

AlertMetric = Literal["error_rate", "p95_latency_ms", "cost_usd", "score_mean"]
AlertComparator = Literal["gt", "lt"]


class OnlineEvalRuleCreate(BaseModel):
    evaluator_id: uuid.UUID
    enabled: bool = True
    sample_rate: float = Field(default=1.0, ge=0.0, le=1.0)
    filter_name: str | None = Field(default=None, max_length=255)
    filter_environment: str | None = Field(default=None, max_length=64)
    filter_status: Literal["ok", "error"] | None = None


class OnlineEvalRuleUpdate(BaseModel):
    enabled: bool | None = None
    sample_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    filter_name: str | None = Field(default=None, max_length=255)
    filter_environment: str | None = Field(default=None, max_length=64)
    filter_status: Literal["ok", "error"] | None = None


class OnlineEvalRuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    evaluator_id: uuid.UUID
    enabled: bool
    sample_rate: float
    filter_name: str | None
    filter_environment: str | None
    filter_status: str | None
    created_at: datetime


class AlertRuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    enabled: bool = True
    metric: AlertMetric
    score_name: str | None = Field(default=None, max_length=120)
    comparator: AlertComparator = "gt"
    threshold: float
    window_minutes: int = Field(default=60, ge=1, le=24 * 60)
    cooldown_minutes: int = Field(default=60, ge=1, le=7 * 24 * 60)
    webhook_url: str = Field(min_length=8, max_length=512)
    webhook_secret: str | None = Field(default=None, max_length=256)

    @model_validator(mode="after")
    def _validate_score_metric(self):
        if self.metric == "score_mean" and not (self.score_name and self.score_name.strip()):
            raise ValueError("score_name is required when metric is 'score_mean'")
        return self


class AlertRuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    enabled: bool | None = None
    metric: AlertMetric | None = None
    score_name: str | None = Field(default=None, max_length=120)
    comparator: AlertComparator | None = None
    threshold: float | None = None
    window_minutes: int | None = Field(default=None, ge=1, le=24 * 60)
    cooldown_minutes: int | None = Field(default=None, ge=1, le=7 * 24 * 60)
    webhook_url: str | None = Field(default=None, min_length=8, max_length=512)
    webhook_secret: str | None = Field(default=None, max_length=256)


class AlertRuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    enabled: bool
    metric: str
    score_name: str | None
    comparator: str
    threshold: float
    window_minutes: int
    cooldown_minutes: int
    webhook_url: str
    has_secret: bool = False
    last_triggered_at: datetime | None
    created_at: datetime


class AlertEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    alert_rule_id: uuid.UUID
    alert_rule_name: str | None = None
    project_id: uuid.UUID
    triggered_at: datetime
    metric_value: float
    threshold: float
    status: str
    error: str | None
