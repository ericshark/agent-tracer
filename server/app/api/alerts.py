import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import ROLE_RANK, require_project_role
from app.api.deps import get_current_user
from app.core.alerts import (
    WebhookValidationError,
    trigger_alert_rule,
    validate_webhook_url,
)
from app.core.audit import record_audit
from app.core.security import encrypt_secret
from app.db import get_db
from app.models import (
    AlertEvent,
    AlertRule,
    Evaluator,
    OnlineEvalRule,
    OrganizationMember,
    Project,
    User,
    utcnow,
)
from app.schemas.alerts import (
    AlertEventOut,
    AlertRuleCreate,
    AlertRuleOut,
    AlertRuleUpdate,
    OnlineEvalRuleCreate,
    OnlineEvalRuleOut,
    OnlineEvalRuleUpdate,
)

router = APIRouter(prefix="/api", tags=["alerts"])


def _alert_rule_out(rule: AlertRule) -> AlertRuleOut:
    out = AlertRuleOut.model_validate(rule)
    out.has_secret = bool(rule.webhook_secret_encrypted)
    return out


async def _load_online_rule(
    db: AsyncSession, user: User, rule_id: uuid.UUID, *, min_role: str = "admin"
) -> OnlineEvalRule:
    row = (
        await db.execute(
            select(OnlineEvalRule, OrganizationMember.role)
            .join(Project, OnlineEvalRule.project_id == Project.id)
            .join(
                OrganizationMember,
                (OrganizationMember.organization_id == Project.organization_id)
                & (OrganizationMember.user_id == user.id),
            )
            .where(OnlineEvalRule.id == rule_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Online evaluation rule not found")
    rule, role = row
    if ROLE_RANK.get(role, 0) < ROLE_RANK[min_role]:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"This action requires the '{min_role}' role or higher"
        )
    return rule


async def _load_alert_rule(
    db: AsyncSession, user: User, rule_id: uuid.UUID, *, min_role: str = "admin"
) -> tuple[AlertRule, Project]:
    row = (
        await db.execute(
            select(AlertRule, Project, OrganizationMember.role)
            .join(Project, AlertRule.project_id == Project.id)
            .join(
                OrganizationMember,
                (OrganizationMember.organization_id == Project.organization_id)
                & (OrganizationMember.user_id == user.id),
            )
            .where(AlertRule.id == rule_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Alert rule not found")
    rule, project, role = row
    if ROLE_RANK.get(role, 0) < ROLE_RANK[min_role]:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"This action requires the '{min_role}' role or higher"
        )
    return rule, project


# --------------------------------------------------------- online eval rules


@router.get(
    "/projects/{project_id}/online-eval-rules", response_model=list[OnlineEvalRuleOut]
)
async def list_online_eval_rules(
    project: Project = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[OnlineEvalRuleOut]:
    rows = (
        await db.execute(
            select(OnlineEvalRule)
            .where(OnlineEvalRule.project_id == project.id)
            .order_by(OnlineEvalRule.created_at)
        )
    ).scalars()
    return [OnlineEvalRuleOut.model_validate(r) for r in rows]


@router.post(
    "/projects/{project_id}/online-eval-rules",
    response_model=OnlineEvalRuleOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_online_eval_rule(
    payload: OnlineEvalRuleCreate,
    project: Project = Depends(require_project_role("admin")),
    db: AsyncSession = Depends(get_db),
) -> OnlineEvalRuleOut:
    evaluator = await db.get(Evaluator, payload.evaluator_id)
    if evaluator is None or evaluator.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Evaluator not found")
    rule = OnlineEvalRule(
        project_id=project.id,
        evaluator_id=evaluator.id,
        enabled=payload.enabled,
        sample_rate=payload.sample_rate,
        filter_name=payload.filter_name.strip() if payload.filter_name else None,
        filter_environment=(
            payload.filter_environment.strip() if payload.filter_environment else None
        ),
        filter_status=payload.filter_status,
    )
    db.add(rule)
    await db.commit()
    await db.refresh(rule)
    return OnlineEvalRuleOut.model_validate(rule)


@router.patch("/online-eval-rules/{rule_id}", response_model=OnlineEvalRuleOut)
async def update_online_eval_rule(
    rule_id: uuid.UUID,
    payload: OnlineEvalRuleUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OnlineEvalRuleOut:
    rule = await _load_online_rule(db, user, rule_id, min_role="admin")
    sent = payload.model_fields_set
    if "enabled" in sent and payload.enabled is not None:
        rule.enabled = payload.enabled
    if "sample_rate" in sent and payload.sample_rate is not None:
        rule.sample_rate = payload.sample_rate
    if "filter_name" in sent:
        rule.filter_name = payload.filter_name.strip() if payload.filter_name else None
    if "filter_environment" in sent:
        rule.filter_environment = (
            payload.filter_environment.strip() if payload.filter_environment else None
        )
    if "filter_status" in sent:
        rule.filter_status = payload.filter_status
    await db.commit()
    await db.refresh(rule)
    return OnlineEvalRuleOut.model_validate(rule)


@router.delete("/online-eval-rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_online_eval_rule(
    rule_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    rule = await _load_online_rule(db, user, rule_id, min_role="admin")
    await db.delete(rule)
    await db.commit()


# --------------------------------------------------------------- alert rules


@router.get("/projects/{project_id}/alerts", response_model=list[AlertRuleOut])
async def list_alert_rules(
    project: Project = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[AlertRuleOut]:
    rows = (
        await db.execute(
            select(AlertRule)
            .where(AlertRule.project_id == project.id)
            .order_by(AlertRule.created_at)
        )
    ).scalars()
    return [_alert_rule_out(r) for r in rows]


@router.post(
    "/projects/{project_id}/alerts",
    response_model=AlertRuleOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_alert_rule(
    payload: AlertRuleCreate,
    project: Project = Depends(require_project_role("admin")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AlertRuleOut:
    try:
        await validate_webhook_url(payload.webhook_url)
    except WebhookValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc

    rule = AlertRule(
        project_id=project.id,
        name=payload.name.strip(),
        enabled=payload.enabled,
        metric=payload.metric,
        score_name=payload.score_name.strip() if payload.score_name else None,
        comparator=payload.comparator,
        threshold=payload.threshold,
        window_minutes=payload.window_minutes,
        cooldown_minutes=payload.cooldown_minutes,
        webhook_url=payload.webhook_url.strip(),
        webhook_secret_encrypted=(
            encrypt_secret(payload.webhook_secret) if payload.webhook_secret else None
        ),
    )
    db.add(rule)
    await db.flush()
    record_audit(
        db,
        organization_id=project.organization_id,
        project_id=project.id,
        actor_id=user.id,
        action="alert_rule.created",
        resource_type="alert_rule",
        resource_id=rule.id,
        metadata={"name": rule.name, "metric": rule.metric, "threshold": rule.threshold},
    )
    await db.commit()
    await db.refresh(rule)
    return _alert_rule_out(rule)


@router.patch("/alerts/{rule_id}", response_model=AlertRuleOut)
async def update_alert_rule(
    rule_id: uuid.UUID,
    payload: AlertRuleUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AlertRuleOut:
    rule, _project = await _load_alert_rule(db, user, rule_id, min_role="admin")
    sent = payload.model_fields_set
    if "webhook_url" in sent and payload.webhook_url is not None:
        try:
            await validate_webhook_url(payload.webhook_url)
        except WebhookValidationError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        rule.webhook_url = payload.webhook_url.strip()
    if "name" in sent and payload.name is not None:
        rule.name = payload.name.strip()
    if "enabled" in sent and payload.enabled is not None:
        rule.enabled = payload.enabled
    if "metric" in sent and payload.metric is not None:
        rule.metric = payload.metric
    if "score_name" in sent:
        rule.score_name = payload.score_name.strip() if payload.score_name else None
    if "comparator" in sent and payload.comparator is not None:
        rule.comparator = payload.comparator
    if "threshold" in sent and payload.threshold is not None:
        rule.threshold = payload.threshold
    if "window_minutes" in sent and payload.window_minutes is not None:
        rule.window_minutes = payload.window_minutes
    if "cooldown_minutes" in sent and payload.cooldown_minutes is not None:
        rule.cooldown_minutes = payload.cooldown_minutes
    if "webhook_secret" in sent:
        rule.webhook_secret_encrypted = (
            encrypt_secret(payload.webhook_secret) if payload.webhook_secret else None
        )
    if rule.metric == "score_mean" and not rule.score_name:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "score_name is required when metric is 'score_mean'",
        )
    await db.commit()
    await db.refresh(rule)
    return _alert_rule_out(rule)


@router.delete("/alerts/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_alert_rule(
    rule_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    rule, project = await _load_alert_rule(db, user, rule_id, min_role="admin")
    record_audit(
        db,
        organization_id=project.organization_id,
        project_id=project.id,
        actor_id=user.id,
        action="alert_rule.deleted",
        resource_type="alert_rule",
        resource_id=rule.id,
        metadata={"name": rule.name},
    )
    await db.delete(rule)
    await db.commit()


@router.post("/alerts/{rule_id}/test", response_model=AlertEventOut)
async def test_alert_rule(
    rule_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AlertEventOut:
    rule, _project = await _load_alert_rule(db, user, rule_id, min_role="admin")
    event = await trigger_alert_rule(db, rule, rule.threshold, utcnow(), is_test=True)
    await db.commit()
    await db.refresh(event)
    out = AlertEventOut.model_validate(event)
    out.alert_rule_name = rule.name
    return out


@router.get("/projects/{project_id}/alert-events", response_model=list[AlertEventOut])
async def list_alert_events(
    project: Project = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[AlertEventOut]:
    rows = (
        await db.execute(
            select(AlertEvent, AlertRule.name)
            .outerjoin(AlertRule, AlertRule.id == AlertEvent.alert_rule_id)
            .where(AlertEvent.project_id == project.id)
            .order_by(AlertEvent.triggered_at.desc())
            .limit(limit)
        )
    ).all()
    out: list[AlertEventOut] = []
    for ev, rule_name in rows:
        item = AlertEventOut.model_validate(ev)
        item.alert_rule_name = rule_name
        out.append(item)
    return out
