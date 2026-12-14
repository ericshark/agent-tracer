import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import (
    get_org_membership,
    lock_account,
    require_org_access,
    require_project_role,
)
from app.api.auth import ensure_personal_org
from app.api.deps import get_current_user
from app.core.audit import record_audit
from app.core.provider_urls import provider_url
from app.core.scores import NOT_EXPERIMENT
from app.core.security import (
    decrypt_secret,
    encrypt_secret,
    generate_api_key,
    mask_secret,
)
from app.db import get_db
from app.models import (
    API_KEY_SCOPES,
    ApiKey,
    ModelPrice,
    OrganizationMember,
    Project,
    ProviderCredential,
    Trace,
    User,
    utcnow,
)
from app.schemas.projects import (
    ApiKeyCreate,
    ApiKeyCreatedOut,
    ApiKeyOut,
    CredentialOut,
    CredentialPut,
    ModelPriceOut,
    ModelPricePut,
    ProjectActivity,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
)

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _project_out(project: Project, role: str | None) -> ProjectOut:
    out = ProjectOut.model_validate(project)
    out.my_role = role
    return out


@router.get("", response_model=list[ProjectOut])
async def list_projects(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[ProjectOut]:
    rows = (
        await db.execute(
            select(Project, OrganizationMember.role)
            .join(
                OrganizationMember,
                (OrganizationMember.organization_id == Project.organization_id)
                & (OrganizationMember.user_id == user.id),
            )
            .order_by(Project.created_at)
        )
    ).all()
    return [_project_out(p, role) for p, role in rows]


@router.get("/activity")
async def project_activity(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> dict[uuid.UUID, ProjectActivity]:
    """Summarize the same 24-hour window as the overview, including idle projects."""
    cutoff = utcnow() - timedelta(hours=24)
    rows = await db.execute(
        select(
            Project.id,
            func.count(Trace.id),
            func.sum(case((Trace.status == "error", 1), else_=0)),
            func.max(Trace.started_at),
        )
        .join(OrganizationMember, OrganizationMember.organization_id == Project.organization_id)
        .where(OrganizationMember.user_id == user.id)
        .outerjoin(
            Trace,
            (Trace.project_id == Project.id) & (Trace.started_at >= cutoff) & NOT_EXPERIMENT,
        )
        .group_by(Project.id)
    )
    return {
        project_id: ProjectActivity(trace_count=count, error_count=errors, last_trace_at=last)
        for project_id, count, errors, last in rows
    }


@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectOut:
    if payload.organization_id is not None:
        org, membership = await require_org_access(
            db, user, payload.organization_id, min_role="admin", lock=True
        )
        org_id = org.id
        role = membership.role
    else:
        await lock_account(db, user)
        org = await ensure_personal_org(db, user)
        org_id = org.id
        _, membership = await require_org_access(db, user, org_id, min_role="admin", lock=True)
        role = membership.role

    project = Project(
        owner_id=user.id,
        organization_id=org_id,
        name=payload.name,
        description=payload.description,
    )
    db.add(project)
    await db.commit()
    await db.refresh(project)
    return _project_out(project, role)


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(
    project: Project = Depends(require_project_role("viewer")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectOut:
    membership = await get_org_membership(db, user, project.organization_id)
    return _project_out(project, membership.role if membership else None)


@router.patch("/{project_id}", response_model=ProjectOut)
async def update_project(
    payload: ProjectUpdate,
    project: Project = Depends(require_project_role("admin")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectOut:
    if payload.name is not None:
        project.name = payload.name
    if payload.description is not None:
        project.description = payload.description
    await db.commit()
    await db.refresh(project)
    membership = await get_org_membership(db, user, project.organization_id)
    return _project_out(project, membership.role if membership else None)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project: Project = Depends(require_project_role("admin")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    record_audit(
        db,
        organization_id=project.organization_id,
        actor_id=user.id,
        action="project.deleted",
        resource_type="project",
        resource_id=project.id,
        metadata={"name": project.name},
    )
    await db.delete(project)
    await db.commit()


# ---------------------------------------------------------------- API keys


@router.get("/{project_id}/api-keys", response_model=list[ApiKeyOut])
async def list_api_keys(
    project: Project = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[ApiKeyOut]:
    result = await db.execute(
        select(ApiKey).where(ApiKey.project_id == project.id).order_by(ApiKey.created_at)
    )
    return [ApiKeyOut.model_validate(k) for k in result.scalars()]


@router.post(
    "/{project_id}/api-keys",
    response_model=ApiKeyCreatedOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_api_key(
    payload: ApiKeyCreate,
    project: Project = Depends(require_project_role("admin")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiKeyCreatedOut:
    plaintext, key_hash, prefix = generate_api_key()
    scopes = sorted(set(payload.scopes)) if payload.scopes else list(API_KEY_SCOPES)
    api_key = ApiKey(
        project_id=project.id,
        name=payload.name,
        key_hash=key_hash,
        key_prefix=prefix,
        scopes=scopes,
    )
    db.add(api_key)
    await db.flush()
    record_audit(
        db,
        organization_id=project.organization_id,
        project_id=project.id,
        actor_id=user.id,
        action="api_key.created",
        resource_type="api_key",
        resource_id=api_key.id,
        metadata={"name": api_key.name, "key_prefix": prefix, "scopes": scopes},
    )
    await db.commit()
    await db.refresh(api_key)
    out = ApiKeyOut.model_validate(api_key)
    return ApiKeyCreatedOut(**out.model_dump(), key=plaintext)


@router.delete("/{project_id}/api-keys/{key_id}", response_model=ApiKeyOut)
async def revoke_api_key(
    key_id: uuid.UUID,
    project: Project = Depends(require_project_role("admin")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiKeyOut:
    api_key = await db.get(ApiKey, key_id)
    if api_key is None or api_key.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "API key not found")
    if api_key.revoked_at is None:
        api_key.revoked_at = utcnow()
        record_audit(
            db,
            organization_id=project.organization_id,
            project_id=project.id,
            actor_id=user.id,
            action="api_key.revoked",
            resource_type="api_key",
            resource_id=api_key.id,
            metadata={"name": api_key.name, "key_prefix": api_key.key_prefix},
        )
        await db.commit()
        await db.refresh(api_key)
    return ApiKeyOut.model_validate(api_key)


# ------------------------------------------------- replay provider credentials


@router.get("/{project_id}/credentials", response_model=list[CredentialOut])
async def list_credentials(
    project: Project = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[CredentialOut]:
    result = await db.execute(
        select(ProviderCredential).where(ProviderCredential.project_id == project.id)
    )
    out = []
    for cred in result.scalars():
        plaintext = decrypt_secret(cred.encrypted_key) or ""
        out.append(
            CredentialOut(
                provider=cred.provider,
                masked_key=mask_secret(plaintext),
                base_url=cred.base_url,
                updated_at=cred.updated_at,
            )
        )
    return out


@router.put("/{project_id}/credentials", response_model=CredentialOut)
async def put_credential(
    payload: CredentialPut,
    project: Project = Depends(require_project_role("admin")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CredentialOut:
    try:
        provider_url(payload.provider, payload.base_url)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    for attempt in range(2):
        result = await db.execute(
            select(ProviderCredential).where(
                ProviderCredential.project_id == project.id,
                ProviderCredential.provider == payload.provider,
            )
        )
        cred = result.scalar_one_or_none()
        if cred is None:
            cred = ProviderCredential(project_id=project.id, provider=payload.provider)
            db.add(cred)
        cred.encrypted_key = encrypt_secret(payload.api_key)
        cred.base_url = payload.base_url
        record_audit(
            db,
            organization_id=project.organization_id,
            project_id=project.id,
            actor_id=user.id,
            action="credential.upserted",
            resource_type="provider_credential",
            resource_id=payload.provider,
            metadata={"provider": payload.provider, "base_url": payload.base_url},
        )
        try:
            await db.commit()
            await db.refresh(cred)
            return CredentialOut(
                provider=cred.provider,
                masked_key=mask_secret(payload.api_key),
                base_url=cred.base_url,
                updated_at=cred.updated_at,
            )
        except IntegrityError:
            await db.rollback()
            if attempt == 1:
                raise
    raise HTTPException(status.HTTP_409_CONFLICT, "Credential conflict")


@router.delete("/{project_id}/credentials/{provider}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_credential(
    provider: str,
    project: Project = Depends(require_project_role("admin")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    result = await db.execute(
        select(ProviderCredential).where(
            ProviderCredential.project_id == project.id,
            ProviderCredential.provider == provider,
        )
    )
    cred = result.scalar_one_or_none()
    if cred is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Credential not found")
    record_audit(
        db,
        organization_id=project.organization_id,
        project_id=project.id,
        actor_id=user.id,
        action="credential.deleted",
        resource_type="provider_credential",
        resource_id=provider,
        metadata={"provider": provider},
    )
    await db.delete(cred)
    await db.commit()


# ------------------------------------------------------- model price overrides


@router.get("/{project_id}/model-prices", response_model=list[ModelPriceOut])
async def list_model_prices(
    project: Project = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[ModelPriceOut]:
    result = await db.execute(
        select(ModelPrice)
        .where(ModelPrice.project_id == project.id)
        .order_by(ModelPrice.model_prefix)
    )
    return [ModelPriceOut.model_validate(p) for p in result.scalars()]


@router.put("/{project_id}/model-prices", response_model=ModelPriceOut)
async def put_model_price(
    payload: ModelPricePut,
    project: Project = Depends(require_project_role("admin")),
    db: AsyncSession = Depends(get_db),
) -> ModelPriceOut:
    """Create or replace the price for a model-name prefix. Applies to spans
    ingested from now on; already-priced spans are not rewritten."""
    prefix = payload.model_prefix.strip().lower()
    for attempt in range(2):
        result = await db.execute(
            select(ModelPrice).where(
                ModelPrice.project_id == project.id, ModelPrice.model_prefix == prefix
            )
        )
        price = result.scalar_one_or_none()
        if price is None:
            price = ModelPrice(project_id=project.id, model_prefix=prefix)
            db.add(price)
        price.input_per_mtok = payload.input_per_mtok
        price.output_per_mtok = payload.output_per_mtok
        price.cache_read_per_mtok = payload.cache_read_per_mtok
        price.cache_write_per_mtok = payload.cache_write_per_mtok
        try:
            await db.commit()
            await db.refresh(price)
            return ModelPriceOut.model_validate(price)
        except IntegrityError:
            await db.rollback()
            if attempt == 1:
                raise
    raise HTTPException(status.HTTP_409_CONFLICT, "Model price conflict")


@router.delete("/{project_id}/model-prices/{price_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_model_price(
    price_id: uuid.UUID,
    project: Project = Depends(require_project_role("admin")),
    db: AsyncSession = Depends(get_db),
) -> None:
    price = await db.get(ModelPrice, price_id)
    if price is None or price.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Model price not found")
    await db.delete(price)
    await db.commit()
