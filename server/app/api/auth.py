import asyncio
import logging
import secrets
from datetime import timedelta
from secrets import token_urlsafe

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import lock_account
from app.api.deps import SESSION_COOKIE, SESSION_SECONDS, enforce_auth_rate_limit, get_current_user
from app.api.live import invalidate_session, invalidate_user_sessions
from app.config import get_settings
from app.core.google_oauth import (
    OAUTH_STATE_COOKIE,
    OAUTH_STATE_COOKIE_PATH,
    OAUTH_STATE_TTL_SECONDS,
    GoogleIdentity,
    GoogleOAuthError,
    create_oauth_flow,
    exchange_code_for_id_token,
    open_oauth_state,
    verify_google_id_token,
)
from app.core.security import hash_api_key, hash_password, verify_password
from app.db import get_db
from app.models import BrowserSession, Organization, OrganizationMember, Project, User, utcnow
from app.schemas.auth import (
    AuthProvidersOut,
    DeleteAccountRequest,
    LoginRequest,
    RegisterRequest,
    UserOut,
)

logger = logging.getLogger("agent_tracer")
router = APIRouter(prefix="/api/auth", tags=["auth"])


async def ensure_personal_org(db: AsyncSession, user: User) -> Organization:
    """Return an organization the user belongs to (preferring owner/admin), creating a
    personal workspace if the user does not belong to any organization yet."""
    existing = (
        await db.execute(
            select(Organization)
            .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
            .where(
                OrganizationMember.user_id == user.id,
                OrganizationMember.role.in_(("owner", "admin")),
            )
            .order_by(Organization.created_at)
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    workspace_name = f"{(user.name or 'Personal').strip()}'s Workspace"[:120]
    org = Organization(name=workspace_name, slug=f"personal-{user.id.hex[:12]}")
    db.add(org)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role="owner"))
    await db.flush()
    return org


@router.get("/providers", response_model=AuthProvidersOut)
async def auth_providers() -> AuthProvidersOut:
    return AuthProvidersOut(google=get_settings().google_oauth_enabled)


def _clear_oauth_state_cookie(response: Response) -> None:
    response.delete_cookie(
        OAUTH_STATE_COOKIE,
        path=OAUTH_STATE_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=get_settings().environment == "production",
    )


def _oauth_error_redirect(error_code: str) -> RedirectResponse:
    response = RedirectResponse(f"/login?error={error_code}", status_code=status.HTTP_302_FOUND)
    _clear_oauth_state_cookie(response)
    return response


async def _resolve_google_user(db: AsyncSession, identity: GoogleIdentity) -> User:
    existing_by_sub = (
        await db.execute(select(User).where(User.google_sub == identity.sub))
    ).scalar_one_or_none()
    if existing_by_sub is not None:
        return existing_by_sub

    existing_by_email = (
        await db.execute(select(User).where(User.email == identity.email))
    ).scalar_one_or_none()
    if existing_by_email is not None:
        if existing_by_email.google_sub is None:
            existing_by_email.google_sub = identity.sub
            await db.flush()
            return existing_by_email
        if existing_by_email.google_sub == identity.sub:
            return existing_by_email
        raise GoogleOAuthError(
            "google_account_conflict",
            "Account email is already linked to a different Google account",
        )

    user = User(
        email=identity.email,
        name=identity.name,
        password_hash=None,
        google_sub=identity.sub,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        retried = (
            await db.execute(select(User).where(User.google_sub == identity.sub))
        ).scalar_one_or_none()
        if retried is not None:
            return retried
        retried_email = (
            await db.execute(select(User).where(User.email == identity.email))
        ).scalar_one_or_none()
        if retried_email is not None and retried_email.google_sub in (None, identity.sub):
            retried_email.google_sub = identity.sub
            await db.flush()
            return retried_email
        raise GoogleOAuthError(
            "google_account_conflict", "Concurrent Google sign-in conflict"
        ) from None

    await ensure_personal_org(db, user)
    return user


@router.get(
    "/google/start",
    dependencies=[Depends(enforce_auth_rate_limit)],
)
async def google_start(
    request: Request,
    next: str | None = Query(default=None),
) -> RedirectResponse:
    try:
        authorize_url, sealed_cookie = create_oauth_flow(request, next)
    except GoogleOAuthError as exc:
        logger.warning("Google OAuth start failed (%s): %s", exc.code, exc.message)
        return _oauth_error_redirect(exc.code)

    response = RedirectResponse(authorize_url, status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        OAUTH_STATE_COOKIE,
        sealed_cookie,
        max_age=OAUTH_STATE_TTL_SECONDS,
        path=OAUTH_STATE_COOKIE_PATH,
        httponly=True,
        secure=get_settings().environment == "production",
        samesite="lax",
    )
    return response


@router.get(
    "/google/callback",
    dependencies=[Depends(enforce_auth_rate_limit)],
)
async def google_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    if error:
        logger.info("Google OAuth returned error parameter: %s", error)
        return _oauth_error_redirect(
            "google_cancelled" if error == "access_denied" else "google_failed"
        )

    settings = get_settings()
    if not settings.google_oauth_enabled:
        return _oauth_error_redirect("google_unavailable")

    if not code or not state:
        return _oauth_error_redirect("google_state_invalid")

    try:
        oauth_state = open_oauth_state(request.cookies.get(OAUTH_STATE_COOKIE))
        if not secrets.compare_digest(oauth_state.state, state):
            raise GoogleOAuthError("google_state_invalid", "OAuth state mismatch")

        client_id = (settings.google_oauth_client_id or "").strip()
        client_secret = (settings.google_oauth_client_secret or "").strip()
        id_token = await exchange_code_for_id_token(
            code=code,
            code_verifier=oauth_state.code_verifier,
            redirect_uri=oauth_state.redirect_uri,
            client_id=client_id,
            client_secret=client_secret,
        )
        identity = await verify_google_id_token(
            id_token,
            client_id=client_id,
            expected_nonce=oauth_state.nonce,
        )
        user = await _resolve_google_user(db, identity)
    except GoogleOAuthError as exc:
        logger.warning("Google OAuth callback failed (%s): %s", exc.code, exc.message)
        return _oauth_error_redirect(exc.code)

    response = RedirectResponse(oauth_state.next_path, status_code=status.HTTP_302_FOUND)
    _clear_oauth_state_cookie(response)
    await start_session(request, response, db, user)
    return response


@router.post(
    "/register",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
async def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> UserOut:
    email = payload.email.lower()
    existing = await db.execute(select(User).where(User.email == email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")
    password_hash = await asyncio.to_thread(hash_password, payload.password)
    user = User(email=email, name=payload.name, password_hash=password_hash)
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "An account with this email already exists"
        ) from None
    await ensure_personal_org(db, user)
    await start_session(request, response, db, user)
    return UserOut.model_validate(user)


@router.post(
    "/login",
    response_model=UserOut,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> UserOut:
    result = await db.execute(select(User).where(User.email == payload.email.lower()))
    user = result.scalar_one_or_none()
    # Verify against a dummy hash on unknown or passwordless accounts to keep timing uniform.
    if user is None or user.password_hash is None:
        await asyncio.to_thread(verify_password, payload.password, _DUMMY_HASH)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    if not await asyncio.to_thread(verify_password, payload.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    await start_session(request, response, db, user)
    return UserOut.model_validate(user)


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(user)


async def start_session(request: Request, response: Response, db: AsyncSession, user: User) -> None:
    previous = request.cookies.get(SESSION_COOKIE)
    await db.execute(delete(BrowserSession).where(BrowserSession.expires_at <= utcnow()))
    if previous:
        prev_hash = hash_api_key(previous)
        await db.execute(delete(BrowserSession).where(BrowserSession.token_hash == prev_hash))
        invalidate_session(prev_hash)
    token = token_urlsafe(32)
    db.add(
        BrowserSession(
            token_hash=hash_api_key(token),
            user_id=user.id,
            expires_at=utcnow() + timedelta(seconds=SESSION_SECONDS),
        )
    )
    await db.commit()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_SECONDS,
        httponly=True,
        secure=get_settings().environment == "production",
        samesite="lax",
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, db: AsyncSession = Depends(get_db)) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        token_hash = hash_api_key(token)
        await db.execute(delete(BrowserSession).where(BrowserSession.token_hash == token_hash))
        await db.commit()
        invalidate_session(token_hash)
    response.delete_cookie(
        SESSION_COOKIE,
        httponly=True,
        samesite="lax",
        secure=get_settings().environment == "production",
    )


@router.delete(
    "/me", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(enforce_auth_rate_limit)]
)
async def delete_account(
    payload: DeleteAccountRequest,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    if user.password_hash is not None:
        if not payload.password or not await asyncio.to_thread(
            verify_password, payload.password, user.password_hash
        ):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Incorrect password")
    else:
        if not payload.confirm_email or payload.confirm_email.lower() != user.email.lower():
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Enter your account email address to confirm deletion",
            )
    await lock_account(db, user)
    # Lock workspaces in a consistent order with membership changes and project creation.
    user_id = user.id
    is_member = (
        select(OrganizationMember.id)
        .where(
            OrganizationMember.organization_id == Organization.id,
            OrganizationMember.user_id == user_id,
        )
        .exists()
    )
    owns_projects = (
        select(Project.id)
        .where(Project.organization_id == Organization.id, Project.owner_id == user_id)
        .exists()
    )
    workspaces = (
        await db.execute(
            select(Organization.id, Organization.name, owns_projects)
            .where(is_member | owns_projects)
            .order_by(Organization.id)
            .with_for_update()
        )
    ).all()
    for workspace_id, workspace_name, has_projects in workspaces:
        members = (
            await db.execute(
                select(OrganizationMember.user_id, OrganizationMember.role)
                .where(OrganizationMember.organization_id == workspace_id)
                .order_by(OrganizationMember.created_at, OrganizationMember.user_id)
            )
        ).all()
        remaining_members = [
            (member_id, role) for member_id, role in members if member_id != user_id
        ]
        if not remaining_members:
            await db.execute(delete(Organization).where(Organization.id == workspace_id))
            continue
        if (user_id, "owner") not in members and not has_projects:
            continue
        successor = next(
            (member_id for member_id, member_role in remaining_members if member_role == "owner"),
            None,
        )
        if successor is None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Assign another owner in Team for {workspace_name} before deleting your account.",
            )
        await db.execute(
            update(Project)
            .where(Project.organization_id == workspace_id, Project.owner_id == user_id)
            .values(owner_id=successor)
        )
    await db.execute(delete(User).where(User.id == user.id))
    await db.commit()
    invalidate_user_sessions(user.id)
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        invalidate_session(hash_api_key(token))
    response.delete_cookie(
        SESSION_COOKIE,
        httponly=True,
        samesite="lax",
        secure=get_settings().environment == "production",
    )


_DUMMY_HASH = hash_password("timing-equalizer-dummy-password")
