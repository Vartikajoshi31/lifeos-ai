import asyncio
import os
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from lifeos.core.config import Settings
from lifeos.db.base import Base
from lifeos.main import create_app

TEST_DATABASE_URL = os.environ.get(
    "LIFEOS_TEST_DATABASE_URL", "postgresql+asyncpg://lifeos:lifeos@localhost:5432/lifeos_test"
)
TEST_REDIS_URL = os.environ.get("LIFEOS_TEST_REDIS_URL", "redis://localhost:6379/1")


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(
        environment="test",
        database_url=TEST_DATABASE_URL,
        redis_url=TEST_REDIS_URL,
        jwt_secret="test-secret-value-that-is-long-enough",
        access_token_ttl_seconds=60,
    )


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[AsyncClient]:
    """A client bound to the real app, backed by a real Postgres and Redis.

    The schema is created from the models and dropped afterwards, so tests never
    depend on leftover state.
    """
    app = create_app(settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://testserver", follow_redirects=True
    ) as http_client:
        # `AsyncClient` does not run lifespan; do it explicitly so app.state is populated.
        async with app.router.lifespan_context(app):
            engine = app.state.engine
            async with engine.begin() as conn:
                await conn.execute(text("DROP SCHEMA public CASCADE"))
                await conn.execute(text("CREATE SCHEMA public"))
                await conn.run_sync(Base.metadata.create_all)
            yield http_client
