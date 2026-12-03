import asyncio
import re
import time

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import get_member_span, get_owned_span, require_project_role
from app.api.deps import get_current_user
from app.core.llm import (
    LLMConfigError,
    LLMRequest,
    complete,
    infer_provider,
    load_credentials,
)
from app.core.pricing import build_price_table, estimate_cost
from app.core.replay import ReplayError, execute_replay
from app.db import get_db
from app.models import ModelPrice, Project, Replay, Span, User
from app.schemas.replay import (
    PlaygroundModelResult,
    PlaygroundModelTarget,
    PlaygroundRunRequest,
    PlaygroundRunResponse,
    ReplayCreate,
    ReplayOut,
)

router = APIRouter(prefix="/api", tags=["replay"])

_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")


def _substitute_vars(text: str, variables: dict[str, str]) -> str:
    if not variables:
        return text
    return _VAR_RE.sub(lambda m: variables.get(m.group(1), m.group(0)), text)


def _apply_variables(
    messages: list[dict], system: str | None, variables: dict[str, str] | None
) -> tuple[list[dict], str | None]:
    if not variables:
        return messages, system
    rendered_system = _substitute_vars(system, variables) if system is not None else None
    rendered_messages = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            rendered_messages.append({**msg, "content": _substitute_vars(content, variables)})
        else:
            rendered_messages.append(msg)
    return rendered_messages, rendered_system


@router.post(
    "/spans/{span_pk}/replays",
    response_model=ReplayOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_replay(
    payload: ReplayCreate,
    span: Span = Depends(get_member_span),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ReplayOut:
    """Safely re-run an LLM span. Executes a single model call with the
    recorded (or edited) input; never touches tools or the original trace."""
    try:
        replay = await execute_replay(db, user, span, payload)
    except ReplayError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return ReplayOut.model_validate(replay)


@router.get("/spans/{span_pk}/replays", response_model=list[ReplayOut])
async def list_replays(
    span: Span = Depends(get_owned_span), db: AsyncSession = Depends(get_db)
) -> list[ReplayOut]:
    result = await db.execute(
        select(Replay).where(Replay.span_pk == span.id).order_by(Replay.created_at.desc())
    )
    return [ReplayOut.model_validate(r) for r in result.scalars()]


@router.post("/projects/{project_id}/playground/run", response_model=PlaygroundRunResponse)
async def run_playground(
    payload: PlaygroundRunRequest,
    project: Project = Depends(require_project_role("member")),
    db: AsyncSession = Depends(get_db),
) -> PlaygroundRunResponse:
    """Execute one prompt across 1–3 models concurrently without DB mutation or tool execution."""
    creds = await load_credentials(db, project.id)
    overrides = await db.execute(select(ModelPrice).where(ModelPrice.project_id == project.id))
    prices = build_price_table(overrides.scalars())

    messages, system = _apply_variables(payload.messages, payload.system, payload.variables)

    async def _run_target(target: PlaygroundModelTarget) -> PlaygroundModelResult:
        provider = target.provider or infer_provider(target.model, creds)
        params = dict(target.params or {})
        max_tokens = int(params.pop("max_tokens", payload.max_tokens))
        started = time.perf_counter()
        try:
            res = await complete(
                LLMRequest(
                    provider=provider,
                    model=target.model,
                    messages=messages,
                    system=system,
                    max_tokens=max_tokens,
                    params=params,
                ),
                creds,
            )
            latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
            cost = None
            if provider != "simulation":
                cost = estimate_cost(
                    target.model,
                    res.input_tokens,
                    res.output_tokens,
                    res.cache_read_tokens,
                    res.cache_creation_tokens,
                    prices,
                )
            return PlaygroundModelResult(
                model=target.model,
                provider=provider,
                status="ok",
                output=res.output,
                latency_ms=latency_ms,
                input_tokens=res.input_tokens,
                output_tokens=res.output_tokens,
                cache_read_tokens=res.cache_read_tokens,
                cost_usd=cost,
            )
        except LLMConfigError as exc:
            return PlaygroundModelResult(
                model=target.model,
                provider=provider,
                status="error",
                error_message=str(exc),
                latency_ms=round((time.perf_counter() - started) * 1000.0, 3),
            )
        except Exception as exc:
            return PlaygroundModelResult(
                model=target.model,
                provider=provider,
                status="error",
                error_message=f"{type(exc).__name__}: {exc}"[:4000],
                latency_ms=round((time.perf_counter() - started) * 1000.0, 3),
            )

    results = await asyncio.gather(*(_run_target(t) for t in payload.targets))
    return PlaygroundRunResponse(results=list(results))
