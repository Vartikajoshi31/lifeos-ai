from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from lifeos import __version__
from lifeos.api import health
from lifeos.api.v1 import auth, me
from lifeos.core.config import Settings, get_settings
from lifeos.core.errors import register_exception_handlers
from lifeos.core.logging import configure_logging
from lifeos.db.session import create_engine, create_session_factory


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    engine = create_engine(settings)
    redis: Redis = Redis.from_url(str(settings.redis_url), decode_responses=True)
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)
    app.state.redis = redis
    try:
        yield
    finally:
        await redis.aclose()
        await engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)

    app = FastAPI(
        title="LifeOS AI API",
        version=__version__,
        openapi_url="/api/v1/openapi.json",
        docs_url=None if settings.is_production else "/docs",
        lifespan=lifespan,
    )
    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)

    v1 = APIRouter(prefix="/api/v1")
    v1.include_router(auth.router)
    v1.include_router(me.router)
    app.include_router(v1)
    app.include_router(health.router)
    return app


app = create_app()
