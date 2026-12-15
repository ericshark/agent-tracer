"""Shared ingest pipeline used by both the native and OTLP endpoints.

Spans are upserted (keyed by trace + span id) so the SDK can stream a span at
start time and complete it later — that is what makes the live view live.
Trace aggregates are recomputed inside the same transaction.
"""

import asyncio
import logging
import uuid
from collections import defaultdict

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import broker, project_channel
from app.core.jobs import notify
from app.core.online_evals import enqueue_online_evals_for_traces
from app.core.pricing import PriceTable, build_price_table, estimate_cost
from app.core.timeutil import as_utc
from app.models import ModelPrice, Project, Span, Trace, utcnow
from app.schemas.ingest import SpanIn, TraceIn
from app.schemas.traces import SpanOut, TraceSummary

logger = logging.getLogger(__name__)

_SQLITE_MAX_RETRIES = 5


def _is_postgres(db: AsyncSession) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


async def ingest_batch(
    db: AsyncSession,
    project: Project,
    traces_in: list[TraceIn],
    spans_in: list[SpanIn],
    *,
    commit: bool = True,
) -> tuple[int, int]:
    trace_meta: dict[str, TraceIn] = {t.trace_id: t for t in traces_in}
    spans_by_trace: dict[str, list[SpanIn]] = defaultdict(list)
    for span in spans_in:
        spans_by_trace[span.trace_id].append(span)

    ordered_trace_ids = sorted(set(trace_meta) | set(spans_by_trace))
    if not ordered_trace_ids:
        return 0, 0

    is_pg = _is_postgres(db)
    attempts = 1 if is_pg else _SQLITE_MAX_RETRIES

    for attempt in range(attempts):
        try:
            touched, touched_spans, accepted_spans, enqueued_evals = await _ingest_once(
                db, project, ordered_trace_ids, trace_meta, spans_by_trace, is_pg=is_pg
            )
            if commit:
                await db.commit()
            else:
                await db.flush()
            break
        except (IntegrityError, OperationalError):
            if is_pg or attempt >= attempts - 1 or not commit:
                raise
            await db.rollback()
            await asyncio.sleep(0.01 * (attempt + 1))
    else:  # pragma: no cover
        return 0, 0

    if commit:
        if enqueued_evals > 0:
            notify()
        # Publish only after the transaction lands, so live clients never see
        # state that later rolled back.
        for trace, span in touched_spans:
            _publish_span(project, trace, span)
        for trace in touched:
            _publish_trace(project, trace)
    return len(touched), accepted_spans


async def _ingest_once(
    db: AsyncSession,
    project: Project,
    ordered_trace_ids: list[str],
    trace_meta: dict[str, TraceIn],
    spans_by_trace: dict[str, list[SpanIn]],
    *,
    is_pg: bool,
) -> tuple[list[Trace], list[tuple[Trace, Span]], int, int]:
    overrides = await db.execute(select(ModelPrice).where(ModelPrice.project_id == project.id))
    prices = build_price_table(overrides.scalars())

    insert_rows = [
        _trace_insert_values(
            project, trace_id, trace_meta.get(trace_id), spans_by_trace.get(trace_id, [])
        )
        for trace_id in ordered_trace_ids
    ]
    if is_pg:
        await db.execute(
            pg_insert(Trace)
            .values(insert_rows)
            .on_conflict_do_nothing(index_elements=["project_id", "trace_id"])
        )
        result = await db.execute(
            select(Trace)
            .where(Trace.project_id == project.id, Trace.trace_id.in_(ordered_trace_ids))
            .order_by(Trace.trace_id)
            .with_for_update()
        )
        traces: dict[str, Trace] = {t.trace_id: t for t in result.scalars()}
    else:
        await db.execute(
            sqlite_insert(Trace)
            .values(insert_rows)
            .on_conflict_do_nothing(index_elements=["project_id", "trace_id"])
        )
        result = await db.execute(
            select(Trace)
            .where(Trace.project_id == project.id, Trace.trace_id.in_(ordered_trace_ids))
            .order_by(Trace.trace_id)
        )
        traces = {t.trace_id: t for t in result.scalars()}

    accepted_spans = 0
    touched: list[Trace] = []
    touched_spans: list[tuple[Trace, Span]] = []
    newly_completed: list[Trace] = []

    for trace_id in ordered_trace_ids:
        meta = trace_meta.get(trace_id)
        batch = spans_by_trace.get(trace_id, [])
        trace = traces.get(trace_id)

        if trace is None:
            prev_status = None
            trace = _create_trace(project, trace_id, meta, batch)
            db.add(trace)
            await db.flush()
            traces[trace_id] = trace
        else:
            prev_status = trace.status
            if meta is not None:
                _apply_trace_meta(trace, meta)

        if batch:
            batch_span_ids = {s.span_id for s in batch}
            loaded = await db.execute(
                select(Span).where(Span.trace_pk == trace.id, Span.span_id.in_(batch_span_ids))
            )
            existing_spans: dict[str, Span] = {s.span_id: s for s in loaded.scalars()}
            upserted = _upsert_spans(db, project, trace, batch, existing_spans, prices)
            accepted_spans += len(upserted)
            touched_spans.extend((trace, s) for s in upserted)
            await db.flush()

        await _recompute_aggregates_sql(
            db, trace, explicit_status=meta.status if meta else None
        )
        if prev_status not in ("ok", "error") and trace.status in ("ok", "error"):
            newly_completed.append(trace)
        touched.append(trace)

    enqueued_evals = await enqueue_online_evals_for_traces(db, project.id, newly_completed)
    return touched, touched_spans, accepted_spans, enqueued_evals


def _merged_trace_meta(existing: dict | None, meta: TraceIn | None) -> dict | None:
    if meta is None:
        return existing
    if meta.metadata is None and meta.git is None and meta.test_results is None:
        return existing
    merged: dict = dict(existing or {})
    if meta.metadata is not None:
        merged = dict(meta.metadata)
        # Preserve already-attached git/test_results if a later update omits them.
        if existing:
            for key in ("git", "test_results"):
                if key not in merged and key in existing:
                    merged[key] = existing[key]
    if meta.git is not None:
        merged["git"] = meta.git.model_dump(mode="json", exclude_none=True)
    if meta.test_results is not None:
        merged["test_results"] = meta.test_results.model_dump(mode="json", exclude_none=True)
    return merged


def _trace_insert_values(
    project: Project, trace_id: str, meta: TraceIn | None, batch: list[SpanIn]
) -> dict:
    root = next((s for s in batch if s.parent_span_id is None), None)
    started = None
    if meta and meta.started_at:
        started = meta.started_at
    elif batch:
        started = min(s.started_at for s in batch)
    name = (meta.name if meta else None) or (root.name if root else None)
    if not name:
        name = batch[0].name if batch else "trace"
    return {
        "id": uuid.uuid4(),
        "created_at": utcnow(),
        "project_id": project.id,
        "trace_id": trace_id,
        "name": name,
        "status": "running",
        "session_id": meta.session_id if meta else None,
        "meta": _merged_trace_meta(None, meta),
        "user_id": meta.user_id if meta else None,
        "tags": meta.tags if meta else None,
        "environment": meta.environment if meta else None,
        "release": meta.release if meta else None,
        "started_at": as_utc(started) or utcnow(),
        "ended_at": as_utc(meta.ended_at) if meta and meta.ended_at else None,
        "span_count": 0,
        "error_count": 0,
        "llm_call_count": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": 0.0,
    }


def _create_trace(
    project: Project, trace_id: str, meta: TraceIn | None, batch: list[SpanIn]
) -> Trace:
    root = next((s for s in batch if s.parent_span_id is None), None)
    started = None
    if meta and meta.started_at:
        started = meta.started_at
    elif batch:
        started = min(s.started_at for s in batch)
    name = (meta.name if meta else None) or (root.name if root else None)
    if not name:
        name = batch[0].name if batch else "trace"
    trace = Trace(
        project_id=project.id,
        trace_id=trace_id,
        name=name,
        session_id=meta.session_id if meta else None,
        meta=_merged_trace_meta(None, meta),
        user_id=meta.user_id if meta else None,
        tags=meta.tags if meta else None,
        environment=meta.environment if meta else None,
        release=meta.release if meta else None,
        started_at=as_utc(started) or utcnow(),
        status="running",
    )
    if meta and meta.ended_at:
        trace.ended_at = as_utc(meta.ended_at)
    return trace


def _apply_trace_meta(trace: Trace, meta: TraceIn) -> None:
    if meta.name:
        trace.name = meta.name
    if meta.session_id:
        trace.session_id = meta.session_id
    if meta.metadata is not None or meta.git is not None or meta.test_results is not None:
        trace.meta = _merged_trace_meta(trace.meta, meta)
    if meta.user_id:
        trace.user_id = meta.user_id
    if meta.tags is not None:
        trace.tags = meta.tags
    if meta.environment:
        trace.environment = meta.environment
    if meta.release:
        trace.release = meta.release
    if meta.started_at:
        trace.started_at = as_utc(meta.started_at)
    if meta.ended_at:
        trace.ended_at = as_utc(meta.ended_at)


def _upsert_spans(
    db: AsyncSession,
    project: Project,
    trace: Trace,
    batch: list[SpanIn],
    existing: dict[str, Span],
    prices: PriceTable,
) -> list[Span]:
    upserted: list[Span] = []
    for span_in in batch:
        span = existing.get(span_in.span_id)
        if span is None:
            span = Span(
                trace_pk=trace.id,
                project_id=project.id,
                span_id=span_in.span_id,
                started_at=as_utc(span_in.started_at),
                name=span_in.name,
            )
            db.add(span)
            existing[span_in.span_id] = span
        _merge_span(span, span_in, prices)
        upserted.append(span)
    return upserted


def _merge_span(span: Span, data: SpanIn, prices: PriceTable) -> None:
    """Newer non-null values win; a start event followed by an end event
    composes into one complete span."""
    span.name = data.name
    span.kind = data.kind
    span.status = data.status
    span.parent_span_id = data.parent_span_id
    span.started_at = as_utc(data.started_at)
    if data.ended_at is not None:
        span.ended_at = as_utc(data.ended_at)
    if data.input is not None:
        span.input = data.input
    if data.output is not None:
        span.output = data.output
    if data.attributes is not None:
        span.attributes = data.attributes
    if data.events is not None:
        span.events = data.events
    if data.model is not None:
        span.model = data.model
    if data.input_tokens is not None:
        span.input_tokens = data.input_tokens
    if data.output_tokens is not None:
        span.output_tokens = data.output_tokens
    if data.cache_read_tokens is not None:
        span.cache_read_tokens = data.cache_read_tokens
    if data.cache_creation_tokens is not None:
        span.cache_creation_tokens = data.cache_creation_tokens
    if data.reasoning_tokens is not None:
        span.reasoning_tokens = data.reasoning_tokens
    if data.ttft_ms is not None:
        span.ttft_ms = data.ttft_ms
    if data.error is not None:
        span.error_type = data.error.type
        span.error_message = data.error.message
        span.error_stacktrace = data.error.stacktrace
    if data.cost_usd is not None:
        span.cost_usd = data.cost_usd
    elif span.cost_usd is None:
        span.cost_usd = estimate_cost(
            span.model,
            span.input_tokens,
            span.output_tokens,
            span.cache_read_tokens,
            span.cache_creation_tokens,
            prices,
        )


async def _recompute_aggregates_sql(
    db: AsyncSession, trace: Trace, explicit_status: str | None = None
) -> None:
    """Recompute Trace summary aggregates via a single SQL query over spans."""
    row = (
        await db.execute(
            select(
                func.count(Span.id),
                func.coalesce(func.sum(case((Span.status == "error", 1), else_=0)), 0),
                func.coalesce(func.sum(case((Span.kind == "LLM", 1), else_=0)), 0),
                func.coalesce(
                    func.sum(
                        func.coalesce(Span.input_tokens, 0)
                        + func.coalesce(Span.cache_read_tokens, 0)
                        + func.coalesce(Span.cache_creation_tokens, 0)
                    ),
                    0,
                ),
                func.coalesce(func.sum(func.coalesce(Span.output_tokens, 0)), 0),
                func.coalesce(func.sum(func.coalesce(Span.cost_usd, 0.0)), 0.0),
                func.min(Span.started_at),
                func.max(Span.ended_at),
                func.coalesce(func.sum(case((Span.ended_at.is_(None), 1), else_=0)), 0),
                func.coalesce(func.sum(case((Span.status == "running", 1), else_=0)), 0),
            ).where(Span.trace_pk == trace.id)
        )
    ).one()

    span_count = int(row[0] or 0)
    trace.span_count = span_count
    trace.error_count = int(row[1] or 0)
    trace.llm_call_count = int(row[2] or 0)
    trace.input_tokens = int(row[3] or 0)
    trace.output_tokens = int(row[4] or 0)
    trace.cost_usd = round(float(row[5] or 0.0), 8)

    min_started = as_utc(row[6])
    max_ended = as_utc(row[7])
    unended_count = int(row[8] or 0)
    running_count = int(row[9] or 0)

    if span_count > 0:
        if min_started is not None:
            trace.started_at = min_started
        if unended_count == 0 and max_ended is not None:
            trace.ended_at = max_ended

    if explicit_status is not None:
        trace.status = explicit_status
        return
    if trace.error_count > 0:
        trace.status = "error"
    elif span_count > 0 and running_count == 0 and trace.ended_at is not None:
        trace.status = "ok"
    else:
        trace.status = "running"


def _publish_trace(project: Project, trace: Trace) -> None:
    broker.publish(
        project_channel(str(project.id)),
        "trace.updated",
        {"trace": TraceSummary.model_validate(trace).model_dump(mode="json")},
    )


def _publish_span(project: Project, trace: Trace, span: Span) -> None:
    broker.publish(
        project_channel(str(project.id)),
        "span.upserted",
        {
            "trace_pk": str(trace.id),
            "trace_id": trace.trace_id,
            "span": SpanOut.model_validate(span).model_dump(mode="json"),
        },
    )
