import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import Text, cast, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import require_project_role
from app.api.deps import get_current_user
from app.api.traces import _escape_like
from app.core.scores import NOT_EXPERIMENT
from app.core.timeutil import as_utc
from app.db import get_db
from app.models import Project, SavedView, Span, Trace, User
from app.schemas.search import (
    SavedViewCreate,
    SavedViewOut,
    SpanSearchHit,
    SpanSearchResponse,
)

router = APIRouter(prefix="/api", tags=["search"])


def _flatten_value(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        return val
    try:
        return json.dumps(val, ensure_ascii=False)
    except Exception:
        return str(val)


def _extract_snippet(span: Span, query: str) -> str:
    haystack = " · ".join(
        part
        for part in (
            span.name or "",
            span.model or "",
            span.error_message or "",
            _flatten_value(span.input)[:4096],
            _flatten_value(span.output)[:4096],
        )
        if part
    )
    if not haystack:
        return ""
    lowered = haystack.lower()
    needle = query.strip().lower()
    idx = lowered.find(needle)
    if idx < 0:
        for token in needle.split():
            if len(token) >= 2:
                idx = lowered.find(token)
                if idx >= 0:
                    break
    if idx < 0:
        return haystack[:160] + ("…" if len(haystack) > 160 else "")
    start = max(0, idx - 60)
    end = min(len(haystack), idx + 120)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(haystack) else ""
    return f"{prefix}{haystack[start:end]}{suffix}"


async def _search_postgres(
    db: AsyncSession,
    project: Project,
    q: str,
    kind: str | None,
    status_filter: str | None,
    limit: int,
) -> SpanSearchResponse:
    params: dict[str, Any] = {
        "project_id": project.id,
        "q": q,
        "limit": limit,
    }
    extra_clauses = []
    if kind:
        extra_clauses.append("s.kind = :kind")
        params["kind"] = kind
    if status_filter:
        extra_clauses.append("s.status = :status")
        params["status"] = status_filter
    extra_sql = (" AND " + " AND ".join(extra_clauses)) if extra_clauses else ""

    count_sql = text(
        f"""
        SELECT count(*)
        FROM spans s
        JOIN traces t ON t.id = s.trace_pk
        WHERE s.project_id = :project_id
          AND (t.environment IS NULL OR t.environment <> 'experiment')
          AND s.search_vector @@ websearch_to_tsquery('english', :q)
          {extra_sql}
        """
    )
    total = int((await db.execute(count_sql, params)).scalar_one() or 0)

    query_sql = text(
        f"""
        SELECT
            s.id AS span_pk,
            s.span_id,
            t.id AS trace_pk,
            t.trace_id,
            t.name AS trace_name,
            s.name,
            s.kind,
            s.status,
            s.model,
            s.started_at,
            s.ended_at,
            ts_headline(
                'english',
                coalesce(s.name, '') || ' ' ||
                coalesce(s.error_message, '') || ' ' ||
                coalesce(left(s.input #>> '{{}}', 2048), '') || ' ' ||
                coalesce(left(s.output #>> '{{}}', 2048), ''),
                websearch_to_tsquery('english', :q),
                'StartSel=, StopSel=, MaxFragments=2, MaxWords=25, MinWords=8'
            ) AS snippet
        FROM spans s
        JOIN traces t ON t.id = s.trace_pk
        WHERE s.project_id = :project_id
          AND (t.environment IS NULL OR t.environment <> 'experiment')
          AND s.search_vector @@ websearch_to_tsquery('english', :q)
          {extra_sql}
        ORDER BY ts_rank(s.search_vector, websearch_to_tsquery('english', :q)) DESC,
                 s.started_at DESC
        LIMIT :limit
        """
    )
    rows = (await db.execute(query_sql, params)).mappings().all()
    items = []
    for row in rows:
        started = as_utc(row["started_at"])
        ended = as_utc(row["ended_at"])
        dur = (
            round((ended - started).total_seconds() * 1000.0, 3)
            if started is not None and ended is not None
            else None
        )
        items.append(
            SpanSearchHit(
                span_pk=row["span_pk"],
                span_id=row["span_id"],
                trace_pk=row["trace_pk"],
                trace_id=row["trace_id"],
                trace_name=row["trace_name"],
                name=row["name"],
                kind=row["kind"],
                status=row["status"],
                model=row["model"],
                started_at=started,
                duration_ms=dur,
                snippet=(row["snippet"] or "")[:240],
            )
        )
    return SpanSearchResponse(query=q, items=items, total=total)


@router.get("/projects/{project_id}/search", response_model=SpanSearchResponse)
async def search_spans(
    project: Project = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
    q: str = Query(..., min_length=1, max_length=255),
    kind: str | None = Query(default=None, max_length=16),
    status_filter: str | None = Query(default=None, alias="status", max_length=16),
    limit: int = Query(default=50, ge=1, le=100),
) -> SpanSearchResponse:
    cleaned = q.strip()
    if not cleaned:
        return SpanSearchResponse(query="", items=[], total=0)

    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        return await _search_postgres(db, project, cleaned, kind, status_filter, limit)

    # SQLite fallback: escaped ILIKE across name, model, error_message, input, output.
    pattern = f"%{_escape_like(cleaned)}%"
    query = (
        select(Span, Trace)
        .join(Trace, Span.trace_pk == Trace.id)
        .where(
            Span.project_id == project.id,
            NOT_EXPERIMENT,
            or_(
                Span.name.ilike(pattern, escape="\\"),
                Span.model.ilike(pattern, escape="\\"),
                Span.error_message.ilike(pattern, escape="\\"),
                cast(Span.input, Text).ilike(pattern, escape="\\"),
                cast(Span.output, Text).ilike(pattern, escape="\\"),
            ),
        )
    )
    if kind:
        query = query.where(Span.kind == kind)
    if status_filter in ("running", "ok", "error"):
        query = query.where(Span.status == status_filter)

    total = int(
        (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one() or 0
    )
    rows = (
        await db.execute(query.order_by(Span.started_at.desc(), Span.id.desc()).limit(limit))
    ).all()
    items = [
        SpanSearchHit(
            span_pk=span.id,
            span_id=span.span_id,
            trace_pk=trace.id,
            trace_id=trace.trace_id,
            trace_name=trace.name,
            name=span.name,
            kind=span.kind,
            status=span.status,
            model=span.model,
            started_at=as_utc(span.started_at),
            duration_ms=span.duration_ms,
            snippet=_extract_snippet(span, cleaned),
        )
        for span, trace in rows
    ]
    return SpanSearchResponse(query=cleaned, items=items, total=total)


# ---------------------------------------------------------------- saved views


@router.get("/projects/{project_id}/views", response_model=list[SavedViewOut])
async def list_saved_views(
    project: Project = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[SavedViewOut]:
    rows = (
        await db.execute(
            select(SavedView)
            .where(SavedView.project_id == project.id)
            .order_by(SavedView.created_at)
        )
    ).scalars()
    return [SavedViewOut.model_validate(v) for v in rows]


@router.post(
    "/projects/{project_id}/views",
    response_model=SavedViewOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_saved_view(
    payload: SavedViewCreate,
    project: Project = Depends(require_project_role("member")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SavedViewOut:
    view = SavedView(
        project_id=project.id,
        created_by=user.id,
        name=payload.name.strip(),
        filters=payload.filters,
    )
    db.add(view)
    await db.commit()
    await db.refresh(view)
    return SavedViewOut.model_validate(view)


@router.delete(
    "/projects/{project_id}/views/{view_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_saved_view(
    view_id: uuid.UUID,
    project: Project = Depends(require_project_role("member")),
    db: AsyncSession = Depends(get_db),
) -> None:
    view = await db.get(SavedView, view_id)
    if view is None or view.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Saved view not found")
    await db.delete(view)
    await db.commit()
