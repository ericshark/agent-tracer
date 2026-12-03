"""Online evaluation engine: runs configured evaluators on sampled live traces."""

import hashlib
import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.evals.registry import run_evaluator
from app.core.jobs import enqueue, job_handler
from app.core.llm import load_credentials
from app.core.pricing import build_price_table
from app.core.scores import publish_score, upsert_score
from app.models import Evaluator, ModelPrice, OnlineEvalRule, Trace
from app.schemas.scores import ScoreBase

logger = logging.getLogger(__name__)

ONLINE_EVAL_JOB_KIND = "online_eval.run"


def should_sample_trace(trace_id: str, sample_rate: float) -> bool:
    """Deterministic SHA-256 hash sampling on `trace_id` against `sample_rate` in [0, 1]."""
    if sample_rate <= 0.0:
        return False
    if sample_rate >= 1.0:
        return True
    digest = hashlib.sha256(trace_id.encode("utf-8")).digest()
    bucket = int.from_bytes(digest[:8], "big") / (1 << 64)
    return bucket < sample_rate


def rule_matches_trace(rule: OnlineEvalRule, trace: Trace) -> bool:
    if not rule.enabled:
        return False
    if trace.environment == "experiment":
        return False
    if rule.filter_status and trace.status != rule.filter_status:
        return False
    if rule.filter_environment and trace.environment != rule.filter_environment:
        return False
    if rule.filter_name and rule.filter_name.lower() not in (trace.name or "").lower():
        return False
    return should_sample_trace(trace.trace_id, rule.sample_rate)


async def enqueue_online_evals_for_traces(
    db: AsyncSession, project_id: uuid.UUID, completed_traces: list[Trace]
) -> int:
    """Enqueue deduplicated `online_eval.run` jobs for newly completed traces."""
    eligible = [
        t for t in completed_traces if t.status in ("ok", "error") and t.environment != "experiment"
    ]
    if not eligible:
        return 0
    rules = list(
        (
            await db.execute(
                select(OnlineEvalRule).where(
                    OnlineEvalRule.project_id == project_id,
                    OnlineEvalRule.enabled.is_(True),
                )
            )
        ).scalars()
    )
    if not rules:
        return 0

    enqueued = 0
    for trace in eligible:
        for rule in rules:
            if not rule_matches_trace(rule, trace):
                continue
            job = await enqueue(
                db,
                ONLINE_EVAL_JOB_KIND,
                {
                    "trace_pk": str(trace.id),
                    "rule_id": str(rule.id),
                    "evaluator_id": str(rule.evaluator_id),
                },
                project_id=project_id,
                dedupe_key=f"online_eval:{trace.id}:{rule.id}",
            )
            if job is not None:
                enqueued += 1
    return enqueued


@job_handler(ONLINE_EVAL_JOB_KIND)
async def handle_online_eval(db: AsyncSession, payload: dict[str, Any]) -> None:
    trace_pk = uuid.UUID(str(payload["trace_pk"]))
    rule_id = uuid.UUID(str(payload["rule_id"]))
    evaluator_id = uuid.UUID(str(payload["evaluator_id"]))

    trace = (
        await db.execute(
            select(Trace).options(selectinload(Trace.spans)).where(Trace.id == trace_pk)
        )
    ).scalar_one_or_none()
    if trace is None:
        return
    evaluator = await db.get(Evaluator, evaluator_id)
    if evaluator is None or evaluator.project_id != trace.project_id:
        return

    creds = await load_credentials(db, trace.project_id)
    overrides = await db.execute(
        select(ModelPrice).where(ModelPrice.project_id == trace.project_id)
    )
    prices = build_price_table(overrides.scalars())

    from app.core.experiments import context_for_trace

    ctx = context_for_trace(trace)
    result = await run_evaluator(
        evaluator.template, evaluator.config, ctx, creds, prices=prices
    )
    if result.error is not None or result.value is None:
        logger.warning(
            "Online eval %s on trace %s returned no score (error=%s)",
            evaluator.name,
            trace.id,
            result.error,
        )
        return

    score = await upsert_score(
        db,
        project_id=trace.project_id,
        trace_pk=trace.id,
        span_pk=None,
        data=ScoreBase(
            name=evaluator.name,
            value=result.value,
            data_type=result.data_type,
            comment=result.comment,
            metadata={**(result.metadata or {}), "online_eval_rule_id": str(rule_id)},
            external_id=f"online_eval:{trace.id}:{rule_id}",
        ),
        source="evaluator",
    )
    await db.commit()
    await db.refresh(score)
    publish_score(score)
