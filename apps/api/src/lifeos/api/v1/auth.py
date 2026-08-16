import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from lifeos.api.deps import ACCESS_COOKIE, REFRESH_COOKIE, CurrentUser, DbDep, SettingsDep
from lifeos.core.config import Settings
from lifeos.core.errors import ProblemError
from lifeos.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from lifeos.db.models import Session as DbSession
from lifeos.db.models import User

from .schemas import LoginRequest, RegisterRequest, TokenResponse, UserResponse

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_cookies(
    response: Response, settings: Settings, *, access_token: str, refresh_token: str
) -> None:
    secure = settings.environment not in ("local", "test")
    response.set_cookie(
        ACCESS_COOKIE,
        access_token,
        max_age=settings.access_token_ttl_seconds,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh_token,
        max_age=settings.refresh_token_ttl_seconds,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/api/v1/auth",
    )


async def _start_session(
    db: AsyncSession, settings: Settings, request: Request, response: Response, user: User
) -> TokenResponse:
    refresh_token = generate_refresh_token()
    session = DbSession(
        user_id=user.id,
        refresh_token_hash=hash_refresh_token(refresh_token),
        user_agent=request.headers.get("user-agent"),
        ip=request.client.host if request.client else None,
        expires_at=datetime.now(UTC) + timedelta(seconds=settings.refresh_token_ttl_seconds),
    )
    db.add(session)
    await db.flush()

    access_token, expires_at = create_access_token(settings, user_id=user.id, session_id=session.id)
    _set_cookies(response, settings, access_token=access_token, refresh_token=refresh_token)
    return TokenResponse(access_token=access_token, expires_at=expires_at)


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest, db: DbDep) -> User:
    user = User(
        email=payload.email.lower(),
        name=payload.name,
        timezone=payload.timezone,
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ProblemError(
            status_code=status.HTTP_409_CONFLICT, title="An account with that email already exists"
        ) from exc
    return user


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
) -> TokenResponse:
    user = (
        await db.execute(select(User).where(User.email == payload.email.lower()))
    ).scalar_one_or_none()
    # Always compare against something so timing does not reveal account existence.
    reference_hash = user.password_hash if user else hash_password(generate_refresh_token())
    if not verify_password(payload.password, reference_hash) or user is None or not user.is_active:
        raise ProblemError(
            status_code=status.HTTP_401_UNAUTHORIZED, title="Invalid email or password"
        )
    return await _start_session(db, settings, request, response, user)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    request: Request, response: Response, db: DbDep, settings: SettingsDep
) -> TokenResponse:
    token = request.cookies.get(REFRESH_COOKIE)
    if not token:
        raise ProblemError(status_code=status.HTTP_401_UNAUTHORIZED, title="Missing refresh token")
    token_hash = hash_refresh_token(token)
    session = (
        await db.execute(select(DbSession).where(DbSession.refresh_token_hash == token_hash))
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    if session is None:
        raise ProblemError(status_code=status.HTTP_401_UNAUTHORIZED, title="Invalid refresh token")
    if session.revoked_at is not None:
        # Reuse of a rotated token: revoke every session for the user.
        await _revoke_all(db, session.user_id, now)
        raise ProblemError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            title="Refresh token reuse detected",
            detail="All sessions for this account have been revoked.",
        )
    if session.expires_at <= now:
        raise ProblemError(status_code=status.HTTP_401_UNAUTHORIZED, title="Refresh token expired")

    user = await db.get(User, session.user_id)
    if user is None or not user.is_active:
        raise ProblemError(status_code=status.HTTP_401_UNAUTHORIZED, title="User not found")

    session.revoked_at = now
    return await _start_session(db, settings, request, response, user)


async def _revoke_all(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> None:
    sessions = (
        await db.execute(
            select(DbSession).where(DbSession.user_id == user_id, DbSession.revoked_at.is_(None))
        )
    ).scalars()
    for existing in sessions:
        existing.revoked_at = now


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, db: DbDep, user: CurrentUser) -> Response:
    token = request.cookies.get(REFRESH_COOKIE)
    if token:
        session = (
            await db.execute(
                select(DbSession).where(
                    DbSession.refresh_token_hash == hash_refresh_token(token),
                    DbSession.user_id == user.id,
                )
            )
        ).scalar_one_or_none()
        if session is not None and session.revoked_at is None:
            session.revoked_at = datetime.now(UTC)
    response.delete_cookie(ACCESS_COOKIE, path="/")
    response.delete_cookie(REFRESH_COOKIE, path="/api/v1/auth")
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
