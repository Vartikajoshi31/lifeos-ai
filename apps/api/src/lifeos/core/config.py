from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, loaded from the environment.

    Every value that differs between local, staging and production lives here; nothing
    environment-specific is read anywhere else in the codebase.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="LIFEOS_",
        extra="ignore",
    )

    environment: Literal["local", "test", "preview", "staging", "production"] = "local"
    debug: bool = False

    database_url: PostgresDsn = Field(
        default=PostgresDsn("postgresql+asyncpg://lifeos:lifeos@localhost:5432/lifeos")
    )
    database_pool_size: int = 10
    database_max_overflow: int = 10

    redis_url: RedisDsn = Field(default=RedisDsn("redis://localhost:6379/0"))

    # 32 bytes is the minimum recommended HMAC key length for SHA-256 (RFC 7518 3.2).
    jwt_secret: str = Field(default="dev-only-insecure-secret-please-replace", min_length=32)
    jwt_algorithm: Literal["HS256"] = "HS256"
    access_token_ttl_seconds: int = 600
    refresh_token_ttl_seconds: int = 60 * 60 * 24 * 30

    cors_origins: list[str] = ["http://localhost:3000"]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
