import base64
import json
import math
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import Integer, and_, case, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import get_member_trace, get_owned_trace
from app.api.deps import get_owned_project
from app.core.scores import NOT_EXPERIMENT, trace_score_briefs
from app.core.timeutil import as_utc
from app.db import get_db
from app.models import Project, Score, Span, Trace, utcnow
from app.schemas.traces import (
    ProjectStats,
    SpanOut,
    StatsBucket,
    TraceDetail,
    TraceListResponse,
    TraceSummary,
)

router = APIRouter(prefix="/api", tags=["traces"])


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _encode_cursor(started_at: datetime, trace_id: uuid.UUID) -> str:
    payload = json.dumps({"s": as_utc(started_at).isoformat(), "i": str(trace_id)}).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _decode_cursor(raw: str) -> tuple[datetime, uuid.UUID | None]:
    """Decode either a composite base64 `(started_at, id)` cursor or a legacy ISO datetime."""
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return as_utc(dt), None
    except ValueError:
        pass
    try:
        padded = raw + "=" * (-len(raw) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
        if not isinstance(data, dict) or "s" not in data or "i" not in data:
            raise ValueError("Invalid cursor structure")
        ts = as_utc(datetime.fromisoformat(str(data["s"]).replace("Z", "+00:00")))
        tid = uuid.UUID(str(data["i"]))
        assert ts is not None
        return ts, tid
    except Exception as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid pagination cursor"
        ) from exc


@router.get("/projects/{project_id}/traces", response_model=TraceListResponse)
async def list_traces(
    project: Project = Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=255),
    session_id: str | None = Query(default=None, max_length=255),
    user_id: str | None = Query(default=None, max_length=255),
    environment: str | None = Query(default=None, max_length=64),
    prompt_revision: str | None = Query(default=None, max_length=128),
    before: str | None = Query(default=None, max_length=255),
    score_name: str | None = Query(default=None, max_length=120),
    score_min: float | None = Query(default=None),
    score_max: float | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> TraceListResponse:
    query = select(Trace).where(Trace.project_id == project.id)
    if status_filter in ("running", "ok", "error"):
        query = query.where(Trace.status == status_filter)
    if session_id:
        query = query.where(Trace.session_id == session_id)
    if user_id:
        query = query.where(Trace.user_id == user_id)
    if environment:
        query = query.where(Trace.environment == environment)
    else:
        query = query.where(NOT_EXPERIMENT)
    if prompt_revision:
        bind = db.get_bind()
        is_pg = bind is not None and bind.dialect.name == "postgresql"
        if is_pg:
            span_match = select(Span.trace_pk).where(
                Span.project_id == project.id,
                or_(
                    Span.attributes.op("->>")("prompt.revision") == prompt_revision,
                    Span.attributes.op("->>")("prompt_revision") == prompt_revision,
                ),
            )
            query = query.where(
                or_(
                    Trace.meta.op("->>")("prompt_revision") == prompt_revision,
                    Trace.meta.op("->>")("prompt.revision") == prompt_revision,
                    Trace.id.in_(span_match),
                )
            )
        else:
            span_match = select(Span.trace_pk).where(
                Span.project_id == project.id,
                or_(
                    func.json_extract(Span.attributes, '$."prompt.revision"') == prompt_revision,
                    func.json_extract(Span.attributes, "$.prompt_revision") == prompt_revision,
                ),
            )
            query = query.where(
                or_(
                    func.json_extract(Trace.meta, "$.prompt_revision") == prompt_revision,
                    func.json_extract(Trace.meta, '$."prompt.revision"') == prompt_revision,
                    Trace.id.in_(span_match),
                )
            )
    if score_name:
        # Traces with at least one matching score in the requested range.
        scored = select(Score.trace_pk).where(
            Score.project_id == project.id, Score.name == score_name
        )
        if score_min is not None:
            scored = scored.where(Score.value >= score_min)
        if score_max is not None:
            scored = scored.where(Score.value <= score_max)
        query = query.where(Trace.id.in_(scored))
    if q:
        pattern = f"%{_escape_like(q)}%"
        query = query.where(
            or_(
                Trace.name.ilike(pattern, escape="\\"),
                Trace.trace_id.ilike(pattern, escape="\\"),
            )
        )

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    if before is not None:
        cursor_ts, cursor_id = _decode_cursor(before)
        if cursor_id is not None:
            query = query.where(
                or_(
                    Trace.started_at < cursor_ts,
                    and_(Trace.started_at == cursor_ts, Trace.id > cursor_id),
                )
            )
        else:
            query = query.where(Trace.started_at < cursor_ts)
    result = await db.execute(
        query.order_by(Trace.started_at.desc(), Trace.id).limit(limit + 1).offset(offset)
    )
    rows = list(result.scalars())
    has_more = len(rows) > limit
    rows = rows[:limit]
    items = [TraceSummary.model_validate(t) for t in rows]
    briefs = await trace_score_briefs(db, [t.id for t in items])
    for item in items:
        item.scores = briefs.get(item.id)
    next_cursor = _encode_cursor(items[-1].started_at, items[-1].id) if has_more and items else None
    return TraceListResponse(
        items=items, total=total, limit=limit, offset=offset, next_cursor=next_cursor
    )


async def _project_stats_postgres(
    db: AsyncSession, project: Project, hours: int, cutoff: datetime
) -> ProjectStats:
    bucket_count = min(48, max(12, hours))
    bucket_width = timedelta(hours=hours) / bucket_count
    width_sec = bucket_width.total_seconds()
    base_filter = (Trace.project_id == project.id, Trace.started_at >= cutoff, NOT_EXPERIMENT)

    duration_ms = func.extract("epoch", Trace.ended_at - Trace.started_at) * 1000.0
    duration_or_null = case((Trace.ended_at.is_not(None), duration_ms), else_=None)

    summary_row = (
        await db.execute(
            select(
                func.count(Trace.id),
                func.coalesce(func.sum(case((Trace.status == "error", 1), else_=0)), 0),
                func.avg(duration_or_null),
                func.percentile_cont(0.95)
                .within_group(duration_ms)
                .filter(Trace.ended_at.is_not(None)),
                func.coalesce(func.sum(Trace.input_tokens), 0),
                func.coalesce(func.sum(Trace.output_tokens), 0),
                func.coalesce(func.sum(Trace.cost_usd), 0.0),
            ).where(*base_filter)
        )
    ).one()

    raw_idx = cast(
        func.floor(func.extract("epoch", Trace.started_at - cutoff) / width_sec), Integer
    )
    bucket_idx = func.least(bucket_count - 1, func.greatest(0, raw_idx))
    bucket_rows = (
        await db.execute(
            select(
                bucket_idx.label("idx"),
                func.count(Trace.id),
                func.coalesce(func.sum(case((Trace.status == "error", 1), else_=0)), 0),
                func.avg(duration_or_null),
                func.coalesce(func.sum(Trace.input_tokens + Trace.output_tokens), 0),
                func.coalesce(func.sum(Trace.cost_usd), 0.0),
            )
            .where(*base_filter)
            .group_by(bucket_idx)
        )
    ).all()

    by_idx = {
        int(idx): (
            int(n),
            int(errs),
            float(avg_d) if avg_d is not None else None,
            int(toks),
            float(cost),
        )
        for idx, n, errs, avg_d, toks, cost in bucket_rows
    }

    trace_count = int(summary_row[0] or 0)
    error_count = int(summary_row[1] or 0)
    avg_dur = float(summary_row[2]) if summary_row[2] is not None else None
    p95_dur = float(summary_row[3]) if summary_row[3] is not None else None

    return ProjectStats(
        window_hours=hours,
        trace_count=trace_count,
        error_count=error_count,
        error_rate=(error_count / trace_count) if trace_count else 0.0,
        avg_duration_ms=avg_dur,
        p95_duration_ms=p95_dur,
        total_input_tokens=int(summary_row[4] or 0),
        total_output_tokens=int(summary_row[5] or 0),
        total_cost_usd=round(float(summary_row[6] or 0.0), 6),
        buckets=[
            StatsBucket(
                bucket_start=cutoff + i * bucket_width,
                trace_count=by_idx[i][0] if i in by_idx else 0,
                error_count=by_idx[i][1] if i in by_idx else 0,
                avg_duration_ms=by_idx[i][2] if i in by_idx else None,
                total_tokens=by_idx[i][3] if i in by_idx else 0,
                cost_usd=round(by_idx[i][4], 6) if i in by_idx else 0.0,
            )
            for i in range(bucket_count)
        ],
    )


@router.get("/projects/{project_id}/stats", response_model=ProjectStats)
async def project_stats(
    project: Project = Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
    hours: int = Query(default=24, ge=1, le=24 * 30),
) -> ProjectStats:
    cutoff = utcnow() - timedelta(hours=hours)
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        return await _project_stats_postgres(db, project, hours, cutoff)
    # SQLite fallback: plain column tuples, not ORM objects.
    rows = (
        await db.execute(
            select(
                Trace.started_at,
                Trace.ended_at,
                Trace.status,
                Trace.input_tokens,
                Trace.output_tokens,
                Trace.cost_usd,
            ).where(Trace.project_id == project.id, Trace.started_at >= cutoff, NOT_EXPERIMENT)
        )
    ).all()

    bucket_count = min(48, max(12, hours))
    bucket_width = timedelta(hours=hours) / bucket_count
    acc = [
        {"n": 0, "errors": 0, "dur": 0.0, "dur_n": 0, "tokens": 0, "cost": 0.0}
        for _ in range(bucket_count)
    ]
    durations: list[float] = []
    error_count = 0
    total_in = total_out = 0
    total_cost = 0.0
    for started_at, ended_at, trace_status, in_tokens, out_tokens, cost in rows:
        started = as_utc(started_at)
        ended = as_utc(ended_at)
        duration = (ended - started).total_seconds() * 1000.0 if ended else None
        index = min(bucket_count - 1, max(0, int((started - cutoff) / bucket_width)))
        bucket = acc[index]
        bucket["n"] += 1
        bucket["tokens"] += in_tokens + out_tokens
        bucket["cost"] += cost
        if trace_status == "error":
            bucket["errors"] += 1
            error_count += 1
        if duration is not None:
            bucket["dur"] += duration
            bucket["dur_n"] += 1
            durations.append(duration)
        total_in += in_tokens
        total_out += out_tokens
        total_cost += cost

    durations.sort()
    p95 = None
    if durations:
        p95 = durations[min(len(durations) - 1, math.ceil(len(durations) * 0.95) - 1)]

    return ProjectStats(
        window_hours=hours,
        trace_count=len(rows),
        error_count=error_count,
        error_rate=(error_count / len(rows)) if rows else 0.0,
        avg_duration_ms=(sum(durations) / len(durations)) if durations else None,
        p95_duration_ms=p95,
        total_input_tokens=total_in,
        total_output_tokens=total_out,
        total_cost_usd=round(total_cost, 6),
        buckets=[
            StatsBucket(
                bucket_start=cutoff + i * bucket_width,
                trace_count=b["n"],
                error_count=b["errors"],
                avg_duration_ms=(b["dur"] / b["dur_n"]) if b["dur_n"] else None,
                total_tokens=b["tokens"],
                cost_usd=round(b["cost"], 6),
            )
            for i, b in enumerate(acc)
        ],
    )


@router.get("/traces/{trace_pk}", response_model=TraceDetail)
async def get_trace(
    trace: Trace = Depends(get_owned_trace), db: AsyncSession = Depends(get_db)
) -> TraceDetail:
    spans = sorted(trace.spans, key=lambda s: as_utc(s.started_at))
    summary = TraceSummary.model_validate(trace)
    summary.scores = (await trace_score_briefs(db, [trace.id])).get(trace.id)
    return TraceDetail(**summary.model_dump(), spans=[SpanOut.model_validate(s) for s in spans])


@router.delete("/traces/{trace_pk}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_trace(
    trace: Trace = Depends(get_member_trace), db: AsyncSession = Depends(get_db)
) -> None:
    await db.delete(trace)
    await db.commit()
