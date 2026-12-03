import asyncio
import json
import time
import uuid
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.api.deps import SESSION_COOKIE, get_current_user, get_owned_project
from app.config import get_settings
from app.core.events import broker, project_channel
from app.core.security import hash_api_key
from app.db import get_session_factory
from app.models import BrowserSession, OrganizationMember, Project, User, utcnow

router = APIRouter(prefix="/api", tags=["live"])

HEARTBEAT_SECONDS = 15
SESSION_CACHE_TTL_SECONDS = 5.0
_MAX_SESSION_CACHE = 10_000

# (token_hash, project_id) -> (expires_monotonic, user_id)
_session_cache: dict[tuple[str, uuid.UUID], tuple[float, uuid.UUID]] = {}
# user_id -> active SSE stream count
_active_streams: dict[uuid.UUID, int] = defaultdict(int)


def invalidate_session(token_hash: str) -> None:
    """Immediately drop cached validity for a revoked/logged-out session."""
    stale = [key for key in _session_cache if key[0] == token_hash]
    for key in stale:
        _session_cache.pop(key, None)


def invalidate_user_sessions(user_id: uuid.UUID) -> None:
    """Immediately drop all cached sessions belonging to a deleted user."""
    stale = [key for key, (_, uid) in _session_cache.items() if uid == user_id]
    for key in stale:
        _session_cache.pop(key, None)


def reset_live_state() -> None:
    """Clear in-process SSE caches/counters (used by tests)."""
    _session_cache.clear()
    _active_streams.clear()


def _prune_session_cache(now: float) -> None:
    if len(_session_cache) < _MAX_SESSION_CACHE:
        return
    expired = [key for key, (until, _) in _session_cache.items() if until <= now]
    for key in expired:
        _session_cache.pop(key, None)
    if len(_session_cache) >= _MAX_SESSION_CACHE:
        _session_cache.clear()


@router.get("/projects/{project_id}/events")
async def stream_project_events(
    request: Request,
    project: Project = Depends(get_owned_project),
    user: User = Depends(get_current_user),
    trace_id: str | None = Query(default=None, pattern="^[0-9a-f]{32}$"),
    limit: int | None = Query(default=None, ge=1, le=1000),
) -> StreamingResponse:
    """Server-Sent Events stream of live trace/span activity for a project.

    - `trace_id` filters the stream to a single trace.
    - `limit` closes the stream after N data events (useful for scripts/tests);
      without it the stream stays open until the client disconnects.
    """
    settings = get_settings()
    user_id = user.id
    if _active_streams[user_id] >= settings.max_sse_streams_per_user:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many concurrent event streams",
        )

    channel = project_channel(str(project.id))
    token_hash = hash_api_key(request.cookies[SESSION_COOKIE])
    cache_key = (token_hash, project.id)
    _prune_session_cache(time.monotonic())
    _session_cache[cache_key] = (time.monotonic() + SESSION_CACHE_TTL_SECONDS, user_id)
    _active_streams[user_id] += 1

    async def session_is_active() -> bool:
        now = time.monotonic()
        cached = _session_cache.get(cache_key)
        if cached is not None and cached[0] > now:
            return True
        async with get_session_factory()() as db:
            active_uid = await db.scalar(
                select(BrowserSession.user_id)
                .join(
                    OrganizationMember,
                    OrganizationMember.user_id == BrowserSession.user_id,
                )
                .join(Project, Project.organization_id == OrganizationMember.organization_id)
                .where(
                    BrowserSession.token_hash == token_hash,
                    BrowserSession.expires_at > utcnow(),
                    Project.id == project.id,
                )
            )
        if active_uid is not None:
            _prune_session_cache(now)
            _session_cache[cache_key] = (now + SESSION_CACHE_TTL_SECONDS, active_uid)
            return True
        _session_cache.pop(cache_key, None)
        return False

    async def event_stream():
        queue = broker.subscribe(channel)
        sent = 0
        try:
            yield f"data: {json.dumps({'type': 'connected'})}\n\n"
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                except TimeoutError:
                    if not await session_is_active():
                        return
                    yield ": heartbeat\n\n"
                    continue
                if trace_id is not None:
                    event_trace_id = payload.get("trace_id") or payload.get("trace", {}).get(
                        "trace_id"
                    )
                    if event_trace_id != trace_id:
                        continue
                if not await session_is_active():
                    return
                yield broker.format_sse(payload)
                sent += 1
                if limit is not None and sent >= limit:
                    return
        finally:
            # Runs on client disconnect (generator cancellation) as well.
            broker.unsubscribe(channel, queue)
            remaining = _active_streams.get(user_id, 1) - 1
            if remaining <= 0:
                _active_streams.pop(user_id, None)
            else:
                _active_streams[user_id] = remaining

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
