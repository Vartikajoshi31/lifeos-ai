from lifeos.core.config import Settings

SECRET = "a-test-secret-value-of-sufficient-length"


def test_defaults_are_local_and_non_production(monkeypatch):
    monkeypatch.delenv("LIFEOS_ENVIRONMENT", raising=False)
    settings = Settings(jwt_secret=SECRET)
    assert settings.environment == "local"
    assert not settings.is_production


def test_environment_prefix_is_respected(monkeypatch):
    monkeypatch.setenv("LIFEOS_ENVIRONMENT", "staging")
    monkeypatch.setenv("LIFEOS_ACCESS_TOKEN_TTL_SECONDS", "42")
    settings = Settings(jwt_secret=SECRET)
    assert settings.environment == "staging"
    assert settings.access_token_ttl_seconds == 42
