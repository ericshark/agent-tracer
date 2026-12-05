"""Authorization for organization- and project-scoped resources.

Every route resolves projects, traces, spans, and other project children through
here so RBAC and cross-organization isolation live in one place.

Role hierarchy:
  viewer < member < admin < owner
"""

import uuid

from fastapi import Depends, HTTPException, Path, status
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.sql import ColumnElement

from app.api.deps import get_current_user
from app.db import get_db
from app.models import Organization, OrganizationMember, Project, Span, Trace, User

ORG_ROLES = ("viewer", "member", "admin", "owner")
ROLE_RANK: dict[str, int] = {
    "viewer": 1,
    "member": 2,
    "admin": 3,
    "owner": 4,
}


def roles_at_least(min_role: str) -> tuple[str, ...]:
    if min_role not in ROLE_RANK:
        raise ValueError(f"Unknown role: {min_role}")
    min_rank = ROLE_RANK[min_role]
    return tuple(role for role, rank in ROLE_RANK.items() if rank >= min_rank)


def can_access(user: User, min_role: str = "viewer") -> ColumnElement[bool]:
    """SQL predicate over Project rows the user may access at `min_role` or higher."""
    allowed = roles_at_least(min_role)
    return exists(
        select(OrganizationMember.id).where(
            OrganizationMember.organization_id == Project.organization_id,
            OrganizationMember.user_id == user.id,
            OrganizationMember.role.in_(allowed),
        )
    )


async def lock_account(db: AsyncSession, user: User) -> None:
    """Serialize account deletion with joining or creating a workspace."""
    user_id = await db.scalar(
        select(User.id).where(User.id == user.id).with_for_update(key_share=True)
    )
    if user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account no longer exists")


async def get_org_membership(
    db: AsyncSession, user: User, organization_id: uuid.UUID
) -> OrganizationMember | None:
    return (
        await db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == user.id,
            )
        )
    ).scalar_one_or_none()


async def require_org_access(
    db: AsyncSession,
    user: User,
    organization_id: uuid.UUID,
    min_role: str = "viewer",
    *,
    lock: bool = False,
) -> tuple[Organization, OrganizationMember]:
    org = await db.get(Organization, organization_id, with_for_update=lock)
    if org is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
    membership = await get_org_membership(db, user, organization_id)
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
    if ROLE_RANK.get(membership.role, 0) < ROLE_RANK[min_role]:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"This action requires the '{min_role}' role or higher"
        )
    return org, membership


async def ensure_project_role(
    db: AsyncSession, user: User, project_id: uuid.UUID, min_role: str = "viewer"
) -> Project:
    """Resolve a project and verify membership + minimum role.

    Non-members receive 404 (no cross-org ID leakage); members with insufficient
    permissions receive 403.
    """
    row = (
        await db.execute(
            select(Project, OrganizationMember.role)
            .join(
                OrganizationMember,
                (OrganizationMember.organization_id == Project.organization_id)
                & (OrganizationMember.user_id == user.id),
            )
            .where(Project.id == project_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    project, role = row
    if ROLE_RANK.get(role, 0) < ROLE_RANK[min_role]:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"This action requires the '{min_role}' role or higher"
        )
    return project


def require_project_role(min_role: str = "viewer"):
    """FastAPI dependency factory returning the project if the user has >= `min_role`."""

    async def dependency(
        project_id: uuid.UUID = Path(...),
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> Project:
        return await ensure_project_role(db, user, project_id, min_role)

    return dependency


async def ensure_resource_role(
    db: AsyncSession,
    user: User,
    project_id: uuid.UUID,
    min_role: str,
    *,
    not_found_detail: str = "Resource not found",
) -> str:
    """Check membership and role for a resource's project."""
    role = (
        await db.execute(
            select(OrganizationMember.role)
            .join(Project, Project.organization_id == OrganizationMember.organization_id)
            .where(Project.id == project_id, OrganizationMember.user_id == user.id)
        )
    ).scalar_one_or_none()
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, not_found_detail)
    if ROLE_RANK.get(role, 0) < ROLE_RANK[min_role]:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"This action requires the '{min_role}' role or higher"
        )
    return role


async def load_trace(
    db: AsyncSession,
    user: User,
    trace_pk: uuid.UUID,
    *,
    with_spans: bool = True,
    min_role: str = "viewer",
) -> Trace:
    query = (
        select(Trace, OrganizationMember.role)
        .join(Project, Trace.project_id == Project.id)
        .join(
            OrganizationMember,
            (OrganizationMember.organization_id == Project.organization_id)
            & (OrganizationMember.user_id == user.id),
        )
        .where(Trace.id == trace_pk)
    )
    if with_spans:
        query = query.options(selectinload(Trace.spans))
    row = (await db.execute(query)).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trace not found")
    trace, role = row
    if ROLE_RANK.get(role, 0) < ROLE_RANK[min_role]:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"This action requires the '{min_role}' role or higher"
        )
    return trace


async def load_span(
    db: AsyncSession,
    user: User,
    span_pk: uuid.UUID,
    *,
    min_role: str = "viewer",
) -> Span:
    row = (
        await db.execute(
            select(Span, OrganizationMember.role)
            .join(Project, Span.project_id == Project.id)
            .join(
                OrganizationMember,
                (OrganizationMember.organization_id == Project.organization_id)
                & (OrganizationMember.user_id == user.id),
            )
            .where(Span.id == span_pk)
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Span not found")
    span, role = row
    if ROLE_RANK.get(role, 0) < ROLE_RANK[min_role]:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"This action requires the '{min_role}' role or higher"
        )
    return span


async def get_owned_trace(
    trace_pk: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Trace:
    return await load_trace(db, user, trace_pk, min_role="viewer")


async def get_owned_span(
    span_pk: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Span:
    return await load_span(db, user, span_pk, min_role="viewer")


async def get_member_trace(
    trace_pk: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Trace:
    return await load_trace(db, user, trace_pk, min_role="member")


async def get_member_span(
    span_pk: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Span:
    return await load_span(db, user, span_pk, min_role="member")
