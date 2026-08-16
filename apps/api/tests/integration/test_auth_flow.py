import pytest

pytestmark = pytest.mark.integration

CREDENTIALS = {"email": "user@example.com", "password": "a-sufficiently-long-password"}


async def register_and_login(client):
    created = await client.post("/api/v1/auth/register", json={**CREDENTIALS, "name": "Ada"})
    assert created.status_code == 201, created.text
    logged_in = await client.post("/api/v1/auth/login", json=CREDENTIALS)
    assert logged_in.status_code == 200, logged_in.text
    return created.json(), logged_in.json()


async def test_register_login_and_read_me(client):
    created, tokens = await register_and_login(client)
    assert created["email"] == CREDENTIALS["email"]
    assert "password" not in created and "password_hash" not in created

    me = await client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
    )
    assert me.status_code == 200
    assert me.json()["id"] == created["id"]


async def test_duplicate_registration_conflicts(client):
    await register_and_login(client)
    again = await client.post("/api/v1/auth/register", json=CREDENTIALS)
    assert again.status_code == 409
    assert again.headers["content-type"].startswith("application/problem+json")


async def test_login_with_wrong_password_is_rejected(client):
    await register_and_login(client)
    response = await client.post(
        "/api/v1/auth/login", json={**CREDENTIALS, "password": "not-the-password"}
    )
    assert response.status_code == 401


async def test_me_requires_authentication(client):
    response = await client.get("/api/v1/me")
    assert response.status_code == 401
    assert response.json()["status"] == 401


async def test_refresh_rotates_and_detects_reuse(client):
    await register_and_login(client)
    stale_refresh = client.cookies.get("lifeos_refresh")

    rotated = await client.post("/api/v1/auth/refresh")
    assert rotated.status_code == 200
    assert client.cookies.get("lifeos_refresh") != stale_refresh

    client.cookies.set("lifeos_refresh", stale_refresh, path="/api/v1/auth")
    reused = await client.post("/api/v1/auth/refresh")
    assert reused.status_code == 401
    assert "reuse" in reused.json()["title"].lower()

    # Reuse revokes every session, so the rotated token is dead too.
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401


async def test_logout_revokes_the_session(client):
    _, tokens = await register_and_login(client)
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert (await client.post("/api/v1/auth/logout", headers=headers)).status_code == 204
    assert (await client.get("/api/v1/me", headers=headers)).status_code == 401


async def test_update_me(client):
    _, tokens = await register_and_login(client)
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    response = await client.patch(
        "/api/v1/me", json={"name": "Grace", "timezone": "Europe/Berlin"}, headers=headers
    )
    assert response.status_code == 200
    assert response.json()["name"] == "Grace"
    assert response.json()["timezone"] == "Europe/Berlin"
