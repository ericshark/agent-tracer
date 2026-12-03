from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import require_project_role
from app.api.traces import _escape_like
from app.core.scores import NOT_EXPERIMENT, trace_score_briefs
from app.core.timeutil import as_utc
from app.db import get_db
from app.models import Project, Span, Trace
from app.schemas.sessions import (
    SessionDetail,
    SessionListResponse,
    SessionSummary,
    SessionTurnOut,
    UserAnalyticsItem,
    UserAnalyticsListResponse,
)
from app.schemas.traces import TraceSummary

router = APIRouter(prefix="/api", tags=["sessions"])


def _duration_ms_expr(db: AsyncSession):
    bind = db.get_bind()
    is_pg = bind is not None and bind.dialect.name == "postgresql"
    if is_pg:
        raw = func.extract("epoch", Trace.ended_at - Trace.started_at) * 1000.0
    else:
        raw = (func.julianday(Trace.ended_at) - func.julianday(Trace.started_at)) * 86400000.0
    return case((Trace.ended_at.is_not(None), raw), else_=0.0)


@router.get("/projects/{project_id}/sessions", response_model=SessionListResponse)
async def list_sessions(
    project: Project = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
    q: str | None = Query(default=None, max_length=255),
    user_id: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> SessionListResponse:
    base_where = [
        Trace.project_id == project.id,
        Trace.session_id.is_not(None),
        Trace.session_id != "",
        NOT_EXPERIMENT,
    ]
    if user_id:
        base_where.append(Trace.user_id == user_id)
    if q:
        pattern = f"%{_escape_like(q)}%"
        base_where.append(
            or_(
                Trace.session_id.ilike(pattern, escape="\\"),
                Trace.user_id.ilike(pattern, escape="\\"),
                Trace.name.ilike(pattern, escape="\\"),
            )
        )

    duration_expr = _duration_ms_expr(db)
    grouped = (
        select(
            Trace.session_id.label("session_id"),
            func.count(Trace.id).label("trace_count"),
            func.coalesce(func.sum(case((Trace.status == "error", 1), else_=0)), 0).label(
                "error_count"
            ),
            func.min(Trace.started_at).label("first_started_at"),
            func.max(Trace.started_at).label("last_started_at"),
            func.coalesce(func.sum(duration_expr), 0.0).label("total_duration_ms"),
            func.coalesce(func.sum(Trace.input_tokens), 0).label("total_input_tokens"),
            func.coalesce(func.sum(Trace.output_tokens), 0).label("total_output_tokens"),
            func.coalesce(func.sum(Trace.cost_usd), 0.0).label("total_cost_usd"),
            func.max(Trace.user_id).label("user_id"),
        )
        .where(*base_where)
        .group_by(Trace.session_id)
    )

    total = (await db.execute(select(func.count()).select_from(grouped.subquery()))).scalar_one()
    rows = (
        await db.execute(
            grouped.order_by(func.max(Trace.started_at).desc(), Trace.session_id)
            .limit(limit)
            .offset(offset)
        )
    ).all()

    session_ids = [r.session_id for r in rows]
    latest_name_by_session: dict[str, str] = {}
    latest_user_by_session: dict[str, str | None] = {}
    if session_ids:
        trace_rows = (
            await db.execute(
                select(Trace.session_id, Trace.name, Trace.user_id, Trace.started_at)
                .where(
                    Trace.project_id == project.id,
                    Trace.session_id.in_(session_ids),
                    NOT_EXPERIMENT,
                )
                .order_by(Trace.started_at.desc(), Trace.id.desc())
            )
        ).all()
        for sid, tname, tuser, _started in trace_rows:
            if sid not in latest_name_by_session:
                latest_name_by_session[sid] = tname
            if sid not in latest_user_by_session and tuser:
                latest_user_by_session[sid] = tuser

    items = [
        SessionSummary(
            session_id=r.session_id,
            trace_count=int(r.trace_count or 0),
            error_count=int(r.error_count or 0),
            first_started_at=as_utc(r.first_started_at),
            last_started_at=as_utc(r.last_started_at),
            total_duration_ms=round(max(0.0, float(r.total_duration_ms or 0.0)), 3),
            total_input_tokens=int(r.total_input_tokens or 0),
            total_output_tokens=int(r.total_output_tokens or 0),
            total_cost_usd=round(float(r.total_cost_usd or 0.0), 6),
            user_id=latest_user_by_session.get(r.session_id, r.user_id),
            latest_trace_name=latest_name_by_session.get(r.session_id, "trace"),
        )
        for r in rows
    ]
    return SessionListResponse(items=items, total=int(total), limit=limit, offset=offset)


@router.get("/projects/{project_id}/sessions/{session_id}", response_model=SessionDetail)
async def get_session_detail(
    session_id: str,
    project: Project = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> SessionDetail:
    traces = list(
        (
            await db.execute(
                select(Trace)
                .where(
                    Trace.project_id == project.id,
                    Trace.session_id == session_id,
                    NOT_EXPERIMENT,
                )
                .order_by(Trace.started_at.asc(), Trace.id.asc())
            )
        ).scalars()
    )
    if not traces:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found")

    trace_pks = [t.id for t in traces]
    span_rows = (
        await db.execute(
            select(Span)
            .where(Span.trace_pk.in_(trace_pks))
            .order_by(Span.started_at.asc(), Span.id.asc())
        )
    ).scalars()
    root_by_trace: dict = {}
    first_by_trace: dict = {}
    for sp in span_rows:
        if sp.trace_pk not in first_by_trace:
            first_by_trace[sp.trace_pk] = sp
        if sp.parent_span_id is None and sp.trace_pk not in root_by_trace:
            root_by_trace[sp.trace_pk] = sp

    briefs = await trace_score_briefs(db, trace_pks)

    turns: list[SessionTurnOut] = []
    total_duration = 0.0
    total_in = 0
    total_out = 0
    total_cost = 0.0
    error_count = 0
    user_id: str | None = None

    for tr in traces:
        summary = TraceSummary.model_validate(tr)
        summary.scores = briefs.get(tr.id)
        root = root_by_trace.get(tr.id) or first_by_trace.get(tr.id)
        turns.append(
            SessionTurnOut(
                **summary.model_dump(),
                root_span_id=root.id if root else None,
                root_input=root.input if root else None,
                root_output=root.output if root else None,
            )
        )
        if tr.duration_ms is not None:
            total_duration += tr.duration_ms
        total_in += tr.input_tokens
        total_out += tr.output_tokens
        total_cost += tr.cost_usd
        if tr.status == "error":
            error_count += 1
        if tr.user_id:
            user_id = tr.user_id

    return SessionDetail(
        session_id=session_id,
        trace_count=len(traces),
        error_count=error_count,
        first_started_at=as_utc(traces[0].started_at),
        last_started_at=as_utc(traces[-1].started_at),
        total_duration_ms=round(total_duration, 3),
        total_input_tokens=total_in,
        total_output_tokens=total_out,
        total_cost_usd=round(total_cost, 6),
        user_id=user_id,
        traces=turns,
    )


@router.get("/projects/{project_id}/users", response_model=UserAnalyticsListResponse)
async def list_users_analytics(
    project: Project = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
    q: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> UserAnalyticsListResponse:
    base_where = [
        Trace.project_id == project.id,
        Trace.user_id.is_not(None),
        Trace.user_id != "",
        NOT_EXPERIMENT,
    ]
    if q:
        pattern = f"%{_escape_like(q)}%"
        base_where.append(Trace.user_id.ilike(pattern, escape="\\"))

    grouped = (
        select(
            Trace.user_id.label("user_id"),
            func.count(Trace.id).label("trace_count"),
            func.count(func.distinct(Trace.session_id)).label("session_count"),
            func.coalesce(func.sum(case((Trace.status == "error", 1), else_=0)), 0).label(
                "error_count"
            ),
            func.coalesce(func.sum(Trace.input_tokens), 0).label("total_input_tokens"),
            func.coalesce(func.sum(Trace.output_tokens), 0).label("total_output_tokens"),
            func.coalesce(func.sum(Trace.cost_usd), 0.0).label("total_cost_usd"),
            func.min(Trace.started_at).label("first_seen_at"),
            func.max(Trace.started_at).label("last_seen_at"),
        )
        .where(*base_where)
        .group_by(Trace.user_id)
    )

    total = (await db.execute(select(func.count()).select_from(grouped.subquery()))).scalar_one()
    rows = (
        await db.execute(
            grouped.order_by(func.max(Trace.started_at).desc(), Trace.user_id)
            .limit(limit)
            .offset(offset)
        )
    ).all()

    items = []
    for r in rows:
        tcount = int(r.trace_count or 0)
        ecount = int(r.error_count or 0)
        tin = int(r.total_input_tokens or 0)
        tout = int(r.total_output_tokens or 0)
        items.append(
            UserAnalyticsItem(
                user_id=r.user_id,
                trace_count=tcount,
                session_count=int(r.session_count or 0),
                error_count=ecount,
                error_rate=round(ecount / tcount, 4) if tcount else 0.0,
                total_input_tokens=tin,
                total_output_tokens=tout,
                total_tokens=tin + tout,
                total_cost_usd=round(float(r.total_cost_usd or 0.0), 6),
                first_seen_at=as_utc(r.first_seen_at),
                last_seen_at=as_utc(r.last_seen_at),
            )
        )
    return UserAnalyticsListResponse(items=items, total=int(total), limit=limit, offset=offset)
