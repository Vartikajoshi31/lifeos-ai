from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request, status
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lifeos.core.config import Settings, get_settings
from lifeos.core.errors import ProblemError
from lifeos.core.security import TokenError, decode_access_token
from lifeos.db.models import Session as DbSession
from lifeos.db.models import User
from lifeos.db.session import session_scope

ACCESS_COOKIE = "lifeos_access"
REFRESH_COOKIE = "lifeos_refresh"


def get_app_settings() -> Settings:
    return get_settings()


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async for session in session_scope(factory):
        yield session


def get_redis(request: Request) -> Redis:
    redis: Redis = request.app.state.redis
    return redis


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
DbDep = Annotated[AsyncSession, Depends(get_db)]
RedisDep = Annotated[Redis, Depends(get_redis)]


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if header and header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.cookies.get(ACCESS_COOKIE)


async def get_current_user(request: Request, db: DbDep, settings: SettingsDep) -> User:
    token = _bearer_token(request)
    if not token:
        raise ProblemError(
            status_code=status.HTTP_401_UNAUTHORIZED, title="Authentication required"
        )
    try:
        claims = decode_access_token(settings, token)
    except TokenError as exc:
        raise ProblemError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            title="Invalid access token",
            detail=str(exc),
        ) from exc

    session = await db.get(DbSession, claims.session_id)
    now = datetime.now(UTC)
    if session is None or session.revoked_at is not None or session.expires_at <= now:
        raise ProblemError(
            status_code=status.HTTP_401_UNAUTHORIZED, title="Session is no longer valid"
        )

    user = (
        await db.execute(select(User).where(User.id == claims.user_id, User.is_active.is_(True)))
    ).scalar_one_or_none()
    if user is None:
        raise ProblemError(status_code=status.HTTP_401_UNAUTHORIZED, title="User not found")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
