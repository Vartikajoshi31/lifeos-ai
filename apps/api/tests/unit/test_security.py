import uuid
from datetime import UTC, datetime

import pytest

from lifeos.core.config import Settings
from lifeos.core.security import (
    TokenError,
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)


@pytest.fixture
def settings() -> Settings:
    return Settings(environment="test", jwt_secret="unit-test-secret-that-is-long-enough")


def test_password_round_trip():
    digest = hash_password("correct horse battery staple")
    assert digest != "correct horse battery staple"
    assert verify_password("correct horse battery staple", digest)
    assert not verify_password("wrong password", digest)


def test_verify_password_rejects_garbage_hash():
    assert not verify_password("anything", "not-a-hash")


def test_refresh_tokens_are_unique_and_hashed():
    first, second = generate_refresh_token(), generate_refresh_token()
    assert first != second
    assert hash_refresh_token(first) == hash_refresh_token(first)
    assert hash_refresh_token(first) != hash_refresh_token(second)


def test_access_token_round_trip(settings: Settings):
    user_id, session_id = uuid.uuid4(), uuid.uuid4()
    token, expires_at = create_access_token(settings, user_id=user_id, session_id=session_id)
    claims = decode_access_token(settings, token)
    assert claims.user_id == user_id
    assert claims.session_id == session_id
    assert claims.expires_at > datetime.now(UTC)
    assert abs((claims.expires_at - expires_at).total_seconds()) < 1


def test_access_token_rejects_other_secret(settings: Settings):
    token, _ = create_access_token(settings, user_id=uuid.uuid4(), session_id=uuid.uuid4())
    other = Settings(environment="test", jwt_secret="a-different-secret-that-is-long-too")
    with pytest.raises(TokenError):
        decode_access_token(other, token)
