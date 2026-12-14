import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# JSON that becomes JSONB on PostgreSQL and plain JSON elsewhere (tests on SQLite).
JSONVariant = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


API_KEY_SCOPES = ("ingest", "read", "write")


class TimestampedUuidMixin:
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class User(TimestampedUuidMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    google_sub: Mapped[str | None] = mapped_column(
        String(255), unique=True, nullable=True, index=True
    )

    projects: Mapped[list["Project"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan"
    )

    @property
    def has_password(self) -> bool:
        return self.password_hash is not None

    @property
    def google_connected(self) -> bool:
        return self.google_sub is not None


class BrowserSession(Base):
    __tablename__ = "browser_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Organization(TimestampedUuidMixin, Base):
    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)

    members: Mapped[list["OrganizationMember"]] = relationship(
        back_populates="organization", cascade="all, delete-orphan", passive_deletes=True
    )
    projects: Mapped[list["Project"]] = relationship(
        back_populates="organization", cascade="all, delete-orphan", passive_deletes=True
    )


class OrganizationMember(TimestampedUuidMixin, Base):
    __tablename__ = "organization_members"
    __table_args__ = (UniqueConstraint("organization_id", "user_id", name="uq_org_member"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # owner | admin | member | viewer
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="member")

    organization: Mapped[Organization] = relationship(back_populates="members")
    user: Mapped[User] = relationship()


class OrganizationInvite(TimestampedUuidMixin, Base):
    __tablename__ = "organization_invites"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="member")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(TimestampedUuidMixin, Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_org_created", "organization_id", "created_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(64))
    meta: Mapped[dict | None] = mapped_column("metadata", JSONVariant)


class Project(TimestampedUuidMixin, Base):
    __tablename__ = "projects"

    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    owner: Mapped[User] = relationship(back_populates="projects")
    organization: Mapped[Organization] = relationship(back_populates="projects")
    api_keys: Mapped[list["ApiKey"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class ApiKey(TimestampedUuidMixin, Base):
    __tablename__ = "api_keys"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # SHA-256 hex digest of the full key. The plaintext key is shown once at creation.
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    # First characters of the key ("at_1a2b3c…") so users can tell keys apart.
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Subset of {"ingest", "read", "write"}. NULL (legacy rows) means all scopes.
    scopes: Mapped[list | None] = mapped_column(JSONVariant, default=lambda: list(API_KEY_SCOPES))

    project: Mapped[Project] = relationship(back_populates="api_keys")

    def has_scope(self, scope: str) -> bool:
        return self.scopes is None or scope in self.scopes


class ProviderCredential(TimestampedUuidMixin, Base):
    """Optional per-project model-provider API key used only by the replay engine.

    The key is encrypted at rest with a Fernet key derived from SECRET_KEY.
    """

    __tablename__ = "provider_credentials"
    __table_args__ = (UniqueConstraint("project_id", "provider", name="uq_provider_cred"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)  # anthropic | openai
    encrypted_key: Mapped[str] = mapped_column(Text, nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(512))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class Trace(TimestampedUuidMixin, Base):
    __tablename__ = "traces"
    __table_args__ = (
        UniqueConstraint("project_id", "trace_id", name="uq_trace_per_project"),
        Index("ix_traces_project_started", "project_id", "started_at"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # W3C-style 32-char lowercase hex id supplied by the SDK / OTLP exporter.
    trace_id: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False, default="trace")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    session_id: Mapped[str | None] = mapped_column(String(255), index=True)
    meta: Mapped[dict | None] = mapped_column("metadata", JSONVariant)
    # End user the run was executed for, plus free-form slicing dimensions.
    user_id: Mapped[str | None] = mapped_column(String(255), index=True)
    tags: Mapped[list | None] = mapped_column(JSONVariant)
    environment: Mapped[str | None] = mapped_column(String(64))
    release: Mapped[str | None] = mapped_column(String(128))

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Aggregates maintained at ingest time.
    span_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    llm_call_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    spans: Mapped[list["Span"]] = relationship(
        back_populates="trace", cascade="all, delete-orphan", passive_deletes=True
    )
    shares: Mapped[list["ShareLink"]] = relationship(
        back_populates="trace", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def duration_ms(self) -> float | None:
        if self.ended_at is None:
            return None
        return (self.ended_at - self.started_at).total_seconds() * 1000.0


class Span(TimestampedUuidMixin, Base):
    __tablename__ = "spans"
    __table_args__ = (
        UniqueConstraint("trace_pk", "span_id", name="uq_span_per_trace"),
        Index("ix_spans_trace_started", "trace_pk", "started_at"),
    )

    trace_pk: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("traces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # W3C-style 16-char lowercase hex id.
    span_id: Mapped[str] = mapped_column(String(16), nullable=False)
    parent_span_id: Mapped[str | None] = mapped_column(String(16))

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # AGENT | LLM | TOOL | CHAIN | RETRIEVER | EMBEDDING | GUARDRAIL | UNKNOWN
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="UNKNOWN")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    input: Mapped[dict | list | str | None] = mapped_column(JSONVariant)
    output: Mapped[dict | list | str | None] = mapped_column(JSONVariant)
    attributes: Mapped[dict | None] = mapped_column(JSONVariant)
    events: Mapped[list | None] = mapped_column(JSONVariant)

    model: Mapped[str | None] = mapped_column(String(128))
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    # `input_tokens` counts uncached input only; cached tokens are tracked apart
    # because they are priced differently.
    cache_read_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_creation_tokens: Mapped[int | None] = mapped_column(BigInteger)
    reasoning_tokens: Mapped[int | None] = mapped_column(BigInteger)
    ttft_ms: Mapped[float | None] = mapped_column(Float)
    cost_usd: Mapped[float | None] = mapped_column(Float)

    error_type: Mapped[str | None] = mapped_column(String(255))
    error_message: Mapped[str | None] = mapped_column(Text)
    error_stacktrace: Mapped[str | None] = mapped_column(Text)

    trace: Mapped[Trace] = relationship(back_populates="spans")
    replays: Mapped[list["Replay"]] = relationship(
        back_populates="span", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def duration_ms(self) -> float | None:
        if self.ended_at is None:
            return None
        return (self.ended_at - self.started_at).total_seconds() * 1000.0


class ShareLink(TimestampedUuidMixin, Base):
    __tablename__ = "share_links"

    trace_pk: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("traces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    trace: Mapped[Trace] = relationship(back_populates="shares")

    @property
    def is_active(self) -> bool:
        if self.revoked_at is not None:
            return False
        if self.expires_at is not None and self.expires_at <= utcnow():
            return False
        return True


class Replay(TimestampedUuidMixin, Base):
    """A safe re-execution of a single LLM span.

    Replays never mutate the original trace; each attempt is stored separately.
    """

    __tablename__ = "replays"

    span_pk: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("spans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    # simulation | anthropic | openai
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    input: Mapped[dict] = mapped_column(JSONVariant, nullable=False)
    output: Mapped[dict | None] = mapped_column(JSONVariant)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ok")
    error_message: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[float | None] = mapped_column(Float)
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cost_usd: Mapped[float | None] = mapped_column(Float)

    span: Mapped[Span] = relationship(back_populates="replays")


class ModelPrice(TimestampedUuidMixin, Base):
    """Per-project price override (USD per 1M tokens), matched by model-name prefix."""

    __tablename__ = "model_prices"
    __table_args__ = (
        UniqueConstraint("project_id", "model_prefix", name="uq_model_price_per_project"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    model_prefix: Mapped[str] = mapped_column(String(128), nullable=False)
    input_per_mtok: Mapped[float] = mapped_column(Float, nullable=False)
    output_per_mtok: Mapped[float] = mapped_column(Float, nullable=False)
    cache_read_per_mtok: Mapped[float | None] = mapped_column(Float)
    cache_write_per_mtok: Mapped[float | None] = mapped_column(Float)


class Job(TimestampedUuidMixin, Base):
    """Durable background job. See app.core.jobs."""

    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_claim", "status", "run_after"),)

    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONVariant, nullable=False, default=dict)
    # queued | running | done | failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    # Optional idempotency key: a second enqueue with the same key is a no-op.
    dedupe_key: Mapped[str | None] = mapped_column(String(255), unique=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class Score(TimestampedUuidMixin, Base):
    """A quality signal attached to a trace or one of its spans.

    Sources: the SDK ("sdk"), the API ("api", e.g. end-user feedback),
    a person in the UI ("human"), or an automated evaluator ("evaluator").
    """

    __tablename__ = "scores"
    __table_args__ = (
        UniqueConstraint("project_id", "external_id", name="uq_score_external_id"),
        Index("ix_scores_project_name_created", "project_id", "name", "created_at"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    trace_pk: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("traces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    span_pk: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("spans.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # numeric | boolean | categorical
    data_type: Mapped[str] = mapped_column(String(16), nullable=False, default="numeric")
    # Numeric value; booleans are stored as 1.0 / 0.0 so they average naturally.
    value: Mapped[float | None] = mapped_column(Float)
    # Label for categorical scores.
    string_value: Mapped[str | None] = mapped_column(String(255))
    comment: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="api")
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    meta: Mapped[dict | None] = mapped_column("metadata", JSONVariant)
    # Caller-supplied idempotency key: re-sending updates instead of duplicating.
    external_id: Mapped[str | None] = mapped_column(String(255))


class ScoreConfig(TimestampedUuidMixin, Base):
    """Declares a named score so the UI can render the right input for it."""

    __tablename__ = "score_configs"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_score_config_name"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    data_type: Mapped[str] = mapped_column(String(16), nullable=False, default="numeric")
    min_value: Mapped[float | None] = mapped_column(Float)
    max_value: Mapped[float | None] = mapped_column(Float)
    categories: Mapped[list | None] = mapped_column(JSONVariant)
    description: Mapped[str | None] = mapped_column(Text)


class Dataset(TimestampedUuidMixin, Base):
    """A named collection of test cases for experiments."""

    __tablename__ = "datasets"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_dataset_name"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    items: Mapped[list["DatasetItem"]] = relationship(
        back_populates="dataset", cascade="all, delete-orphan", passive_deletes=True
    )


class DatasetItem(TimestampedUuidMixin, Base):
    """One test case: an input, optionally the output it should produce."""

    __tablename__ = "dataset_items"
    __table_args__ = (Index("ix_dataset_items_dataset_created", "dataset_id", "created_at"),)

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    input: Mapped[dict | list | str | None] = mapped_column(JSONVariant)
    expected_output: Mapped[dict | list | str | None] = mapped_column(JSONVariant)
    meta: Mapped[dict | None] = mapped_column("metadata", JSONVariant)
    # Where the case came from, when it was captured from production.
    source_trace_pk: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("traces.id", ondelete="SET NULL")
    )
    source_span_pk: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("spans.id", ondelete="SET NULL")
    )
    # Archived items are kept for past experiments but skipped by new ones.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    dataset: Mapped[Dataset] = relationship(back_populates="items")


class Evaluator(TimestampedUuidMixin, Base):
    """A configured instance of an evaluator template (see app.core.evals)."""

    __tablename__ = "evaluators"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_evaluator_name"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Also the name of the score it produces.
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    template: Mapped[str] = mapped_column(String(64), nullable=False)
    config: Mapped[dict] = mapped_column(JSONVariant, nullable=False, default=dict)


class ExperimentBaseline(Base):
    """Dataset IDs are globally unique and belong to one project."""

    __tablename__ = "experiment_baselines"
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), primary_key=True
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("experiments.id", ondelete="CASCADE")
    )


class Experiment(TimestampedUuidMixin, Base):
    """One run of a target (a prompt, a model, or your own code) over a dataset."""

    __tablename__ = "experiments"
    __table_args__ = (Index("ix_experiments_project_created", "project_id", "created_at"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("datasets.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    # pending | running | completed | failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    # {"type": "sdk"} | {"type": "prompt", "model": …, "system": …, "messages": […]}
    target: Mapped[dict] = mapped_column(JSONVariant, nullable=False, default=dict)
    evaluator_snapshot: Mapped[list | None] = mapped_column(JSONVariant)
    case_revision: Mapped[str | None] = mapped_column(String(64))
    evaluator_ids: Mapped[list] = mapped_column(JSONVariant, nullable=False, default=list)
    # Aggregates written when the run finishes (see core.experiments.summarize).
    summary: Mapped[dict | None] = mapped_column(JSONVariant)
    meta: Mapped[dict | None] = mapped_column("metadata", JSONVariant)
    error: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    items: Mapped[list["ExperimentItem"]] = relationship(
        back_populates="experiment", cascade="all, delete-orphan", passive_deletes=True
    )


class ExperimentItem(TimestampedUuidMixin, Base):
    """One test case's result within an experiment."""

    __tablename__ = "experiment_items"

    experiment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("experiments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dataset_item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("dataset_items.id", ondelete="SET NULL"), index=True
    )
    case_metadata: Mapped[dict | None] = mapped_column(JSONVariant)
    case_id: Mapped[str | None] = mapped_column(String(200))
    # Snapshots, so editing the dataset later never rewrites a past result.
    input: Mapped[dict | list | str | None] = mapped_column(JSONVariant)
    expected_output: Mapped[dict | list | str | None] = mapped_column(JSONVariant)
    output: Mapped[dict | list | str | None] = mapped_column(JSONVariant)
    # pending | ok | error
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    error: Mapped[str | None] = mapped_column(Text)
    # Wire id of the trace the run produced; resolved to trace_pk once ingested.
    trace_id: Mapped[str | None] = mapped_column(String(32))
    trace_pk: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("traces.id", ondelete="SET NULL"))
    latency_ms: Mapped[float | None] = mapped_column(Float)
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    # name → {"value", "data_type", "comment", "source"}; also mirrored as Score
    # rows on the trace when there is one.
    scores: Mapped[dict | None] = mapped_column(JSONVariant)
    evaluated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    experiment: Mapped[Experiment] = relationship(back_populates="items")


class OnlineEvalRule(TimestampedUuidMixin, Base):
    """Automatically runs an evaluator on sampled completed live traces."""

    __tablename__ = "online_eval_rules"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evaluator_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluators.id", ondelete="CASCADE"), nullable=False, index=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sample_rate: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    filter_name: Mapped[str | None] = mapped_column(String(255))
    filter_environment: Mapped[str | None] = mapped_column(String(64))
    filter_status: Mapped[str | None] = mapped_column(String(16))


class AlertRule(TimestampedUuidMixin, Base):
    """Threshold alert over project telemetry delivered via HTTPS webhook."""

    __tablename__ = "alert_rules"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # error_rate | p95_latency_ms | cost_usd | score_mean
    metric: Mapped[str] = mapped_column(String(32), nullable=False)
    score_name: Mapped[str | None] = mapped_column(String(120))
    # gt | lt
    comparator: Mapped[str] = mapped_column(String(8), nullable=False, default="gt")
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    window_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    cooldown_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    webhook_url: Mapped[str] = mapped_column(String(512), nullable=False)
    webhook_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    last_triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AlertEvent(TimestampedUuidMixin, Base):
    """Audit record of an alert firing and its webhook delivery outcome."""

    __tablename__ = "alert_events"
    __table_args__ = (Index("ix_alert_events_project_triggered", "project_id", "triggered_at"),)

    alert_rule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("alert_rules.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    triggered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )
    metric_value: Mapped[float] = mapped_column(Float, nullable=False)
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    # sent | failed
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error: Mapped[str | None] = mapped_column(Text)


class SavedView(TimestampedUuidMixin, Base):
    """A named filter preset saved on a project's overview."""

    __tablename__ = "saved_views"
    __table_args__ = (Index("ix_saved_views_project_created", "project_id", "created_at"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    filters: Mapped[dict] = mapped_column(JSONVariant, nullable=False, default=dict)
