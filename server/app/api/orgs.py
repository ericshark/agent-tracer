import re
import uuid
from datetime import timedelta
from secrets import token_urlsafe

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import ROLE_RANK, lock_account, require_org_access
from app.api.deps import get_current_user
from app.core.audit import record_audit
from app.core.security import hash_api_key
from app.core.timeutil import as_utc
from app.db import get_db
from app.models import (
    AuditLog,
    Organization,
    OrganizationInvite,
    OrganizationMember,
    User,
    utcnow,
)
from app.schemas.orgs import (
    AuditLogList,
    AuditLogOut,
    OrganizationCreate,
    OrganizationOut,
    OrgInviteAccept,
    OrgInviteCreate,
    OrgInviteCreatedOut,
    OrgInviteOut,
    OrgMemberOut,
    OrgMemberRoleUpdate,
)

router = APIRouter(prefix="/api", tags=["organizations"])


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    base = (slug or "workspace")[:80]
    return f"{base}-{uuid.uuid4().hex[:8]}"


@router.get("/orgs", response_model=list[OrganizationOut])
async def list_orgs(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[OrganizationOut]:
    rows = (
        await db.execute(
            select(Organization, OrganizationMember.role)
            .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
            .where(OrganizationMember.user_id == user.id)
            .order_by(Organization.created_at)
        )
    ).all()
    org_ids = [org.id for org, _ in rows]
    counts: dict[uuid.UUID, int] = {}
    if org_ids:
        count_rows = (
            await db.execute(
                select(OrganizationMember.organization_id, func.count(OrganizationMember.id))
                .where(OrganizationMember.organization_id.in_(org_ids))
                .group_by(OrganizationMember.organization_id)
            )
        ).all()
        counts = {oid: int(cnt) for oid, cnt in count_rows}
    return [
        OrganizationOut(
            id=org.id,
            name=org.name,
            slug=org.slug,
            created_at=org.created_at,
            my_role=role,
            member_count=counts.get(org.id, 1),
        )
        for org, role in rows
    ]


@router.post("/orgs", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED)
async def create_org(
    payload: OrganizationCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OrganizationOut:
    await lock_account(db, user)
    slug = payload.slug or _slugify(payload.name)
    org = Organization(name=payload.name.strip(), slug=slug)
    db.add(org)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "An organization with that slug already exists"
        ) from None
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role="owner"))
    await db.commit()
    await db.refresh(org)
    return OrganizationOut(
        id=org.id,
        name=org.name,
        slug=org.slug,
        created_at=org.created_at,
        my_role="owner",
        member_count=1,
    )


@router.get("/orgs/{org_id}/members", response_model=list[OrgMemberOut])
async def list_members(
    org_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[OrgMemberOut]:
    await require_org_access(db, user, org_id, min_role="viewer")
    rows = (
        await db.execute(
            select(OrganizationMember, User)
            .join(User, User.id == OrganizationMember.user_id)
            .where(OrganizationMember.organization_id == org_id)
            .order_by(OrganizationMember.created_at)
        )
    ).all()
    return [
        OrgMemberOut(
            user_id=member_user.id,
            email=member_user.email,
            name=member_user.name,
            role=membership.role,
            created_at=membership.created_at,
        )
        for membership, member_user in rows
    ]


@router.patch("/orgs/{org_id}/members/{member_user_id}", response_model=OrgMemberOut)
async def update_member_role(
    org_id: uuid.UUID,
    member_user_id: uuid.UUID,
    payload: OrgMemberRoleUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OrgMemberOut:
    org, actor_membership = await require_org_access(db, user, org_id, min_role="admin", lock=True)
    row = (
        await db.execute(
            select(OrganizationMember, User)
            .join(User, User.id == OrganizationMember.user_id)
            .where(
                OrganizationMember.organization_id == org.id,
                OrganizationMember.user_id == member_user_id,
            )
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    target, target_user = row

    if (target.role == "owner" or payload.role == "owner") and actor_membership.role != "owner":
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only an organization owner may assign or modify owner role"
        )
    if target.role == "owner" and payload.role != "owner":
        owner_count = (
            await db.execute(
                select(func.count(OrganizationMember.id)).where(
                    OrganizationMember.organization_id == org.id,
                    OrganizationMember.role == "owner",
                )
            )
        ).scalar_one()
        if owner_count <= 1:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Organization must retain at least one owner"
            )

    old_role = target.role
    target.role = payload.role
    record_audit(
        db,
        organization_id=org.id,
        actor_id=user.id,
        action="org.member_role_changed",
        resource_type="organization_member",
        resource_id=target_user.id,
        metadata={"email": target_user.email, "from": old_role, "to": payload.role},
    )
    await db.commit()
    return OrgMemberOut(
        user_id=target_user.id,
        email=target_user.email,
        name=target_user.name,
        role=target.role,
        created_at=target.created_at,
    )


@router.delete(
    "/orgs/{org_id}/members/{member_user_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def remove_member(
    org_id: uuid.UUID,
    member_user_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    org, actor_membership = await require_org_access(db, user, org_id, min_role="admin", lock=True)
    row = (
        await db.execute(
            select(OrganizationMember, User)
            .join(User, User.id == OrganizationMember.user_id)
            .where(
                OrganizationMember.organization_id == org.id,
                OrganizationMember.user_id == member_user_id,
            )
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    target, target_user = row
    if target.role == "owner":
        if actor_membership.role != "owner":
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Only an organization owner may remove another owner"
            )
        owner_count = (
            await db.execute(
                select(func.count(OrganizationMember.id)).where(
                    OrganizationMember.organization_id == org.id,
                    OrganizationMember.role == "owner",
                )
            )
        ).scalar_one()
        if owner_count <= 1:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Cannot remove the last owner of an organization"
            )

    record_audit(
        db,
        organization_id=org.id,
        actor_id=user.id,
        action="org.member_removed",
        resource_type="organization_member",
        resource_id=target_user.id,
        metadata={"email": target_user.email, "role": target.role},
    )
    await db.delete(target)
    await db.commit()


@router.get("/orgs/{org_id}/invites", response_model=list[OrgInviteOut])
async def list_invites(
    org_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[OrgInviteOut]:
    org, _ = await require_org_access(db, user, org_id, min_role="admin")
    rows = (
        await db.execute(
            select(OrganizationInvite)
            .where(
                OrganizationInvite.organization_id == org.id,
                OrganizationInvite.accepted_at.is_(None),
            )
            .order_by(OrganizationInvite.created_at.desc())
        )
    ).scalars()
    return [OrgInviteOut.model_validate(inv) for inv in rows]


@router.post(
    "/orgs/{org_id}/invites",
    response_model=OrgInviteCreatedOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_invite(
    org_id: uuid.UUID,
    payload: OrgInviteCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OrgInviteCreatedOut:
    org, actor_membership = await require_org_access(db, user, org_id, min_role="admin", lock=True)
    if ROLE_RANK[payload.role] > ROLE_RANK[actor_membership.role]:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Cannot invite a member with a higher role than your own",
        )
    token = token_urlsafe(32)
    invite = OrganizationInvite(
        organization_id=org.id,
        email=payload.email.lower(),
        role=payload.role,
        token_hash=hash_api_key(token),
        invited_by=user.id,
        expires_at=utcnow() + timedelta(hours=payload.expires_in_hours),
    )
    db.add(invite)
    await db.flush()
    record_audit(
        db,
        organization_id=org.id,
        actor_id=user.id,
        action="org.invite_created",
        resource_type="organization_invite",
        resource_id=invite.id,
        metadata={"email": invite.email, "role": invite.role},
    )
    await db.commit()
    await db.refresh(invite)
    out = OrgInviteOut.model_validate(invite)
    return OrgInviteCreatedOut(**out.model_dump(), token=token)


@router.delete(
    "/orgs/{org_id}/invites/{invite_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def revoke_invite(
    org_id: uuid.UUID,
    invite_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    org, _ = await require_org_access(db, user, org_id, min_role="admin", lock=True)
    invite = await db.get(OrganizationInvite, invite_id)
    if invite is None or invite.organization_id != org.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invite not found")
    await db.delete(invite)
    await db.commit()


@router.post("/invites/accept", response_model=OrganizationOut)
async def accept_invite(
    payload: OrgInviteAccept,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OrganizationOut:
    await lock_account(db, user)
    token_hash = hash_api_key(payload.token)
    org_id = await db.scalar(
        select(OrganizationInvite.organization_id).where(
            OrganizationInvite.token_hash == token_hash
        )
    )
    if org_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invite not found or already used")
    org = await db.get(Organization, org_id, with_for_update=True)
    if org is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
    invite = await db.scalar(
        select(OrganizationInvite).where(OrganizationInvite.token_hash == token_hash)
    )
    if invite is None or invite.accepted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invite not found or already used")
    expires = as_utc(invite.expires_at)
    if expires is None or expires <= utcnow():
        raise HTTPException(status.HTTP_410_GONE, "Invite has expired")
    if invite.email.lower() != user.email.lower():
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "This invite was issued for a different email address",
        )

    existing = (
        await db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == org.id,
                OrganizationMember.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=invite.role))
        final_role = invite.role
    else:
        final_role = existing.role
    invite.accepted_at = utcnow()
    record_audit(
        db,
        organization_id=org.id,
        actor_id=user.id,
        action="org.invite_accepted",
        resource_type="organization_invite",
        resource_id=invite.id,
        metadata={"email": user.email, "role": final_role},
    )
    await db.commit()

    member_count = (
        await db.execute(
            select(func.count(OrganizationMember.id)).where(
                OrganizationMember.organization_id == org.id
            )
        )
    ).scalar_one()
    return OrganizationOut(
        id=org.id,
        name=org.name,
        slug=org.slug,
        created_at=org.created_at,
        my_role=final_role,
        member_count=int(member_count),
    )


@router.get("/orgs/{org_id}/audit-logs", response_model=AuditLogList)
async def list_audit_logs(
    org_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    action: str | None = Query(default=None, max_length=64),
    resource_type: str | None = Query(default=None, max_length=64),
    project_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> AuditLogList:
    org, _ = await require_org_access(db, user, org_id, min_role="admin")
    query = select(AuditLog).where(AuditLog.organization_id == org.id)
    if action:
        query = query.where(AuditLog.action == action)
    if resource_type:
        query = query.where(AuditLog.resource_type == resource_type)
    if project_id is not None:
        query = query.where(AuditLog.project_id == project_id)

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    rows = (
        await db.execute(
            select(AuditLog, User.email, User.name)
            .outerjoin(User, User.id == AuditLog.actor_id)
            .where(AuditLog.id.in_(query.with_only_columns(AuditLog.id)))
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    items = [
        AuditLogOut(
            id=log.id,
            organization_id=log.organization_id,
            project_id=log.project_id,
            actor_id=log.actor_id,
            actor_email=actor_email,
            actor_name=actor_name,
            action=log.action,
            resource_type=log.resource_type,
            resource_id=log.resource_id,
            metadata=log.meta,
            created_at=log.created_at,
        )
        for log, actor_email, actor_name in rows
    ]
    return AuditLogList(items=items, total=int(total), limit=limit, offset=offset)
