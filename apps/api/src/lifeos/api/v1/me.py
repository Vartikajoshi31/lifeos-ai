from fastapi import APIRouter

from lifeos.api.deps import CurrentUser, DbDep
from lifeos.db.models import User

from .schemas import UpdateMeRequest, UserResponse

router = APIRouter(tags=["me"])


@router.get("/me", response_model=UserResponse)
async def read_me(user: CurrentUser) -> User:
    return user


@router.patch("/me", response_model=UserResponse)
async def update_me(payload: UpdateMeRequest, user: CurrentUser, db: DbDep) -> User:
    if payload.name is not None:
        user.name = payload.name
    if payload.timezone is not None:
        user.timezone = payload.timezone
    db.add(user)
    await db.flush()
    return user
