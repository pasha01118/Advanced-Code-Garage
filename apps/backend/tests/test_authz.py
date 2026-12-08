"""Regression tests for the auth/authz gaps found in review."""

import asyncio

import httpx
import pytest
from fastapi import HTTPException

from app.core.auth import require_authenticated
from app.core.config import Settings
from app.services.ai_integration import AIIntegrationService, SessionModelCache
from tests.fakes import FakeAIKeysRepository


def test_projects_are_owner_scoped(client, fakes):
    created = client.post(
        "/api/v1/projects/",
        json={"name": "Mine", "description": "owned by test-user"},
    )
    assert created.status_code == 200
    mine = created.json()["id"]

    other = asyncio.run(fakes["projects"].create("Theirs", owner_id="someone-else"))

    response = client.get(f"/api/v1/projects/{other['id']}")
    assert response.status_code == 404

    listing = client.get("/api/v1/projects/")
    assert listing.status_code == 200
    ids = [p["id"] for p in listing.json()["projects"]]
    assert mine in ids
    assert other["id"] not in ids


def test_log_stream_requires_auth(bare_client):
    assert bare_client.get("/api/v1/logs/stream").status_code == 401


def test_admin_state_requires_auth(bare_client):
    assert bare_client.get("/api/v1/admin/state").status_code == 401


def test_auth_me_exposes_backend_admin_decision(client, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        "app.core.auth.get_settings",
        lambda: SimpleNamespace(admin_user_ids="test-user"),
    )
    assert client.get("/api/v1/auth/me").json()["is_admin"] is True

    monkeypatch.setattr(
        "app.core.auth.get_settings",
        lambda: SimpleNamespace(admin_user_ids=""),
    )
    assert client.get("/api/v1/auth/me").json()["is_admin"] is False


def test_production_cors_uses_exact_tls_origins_and_rejects_wildcards():
    assert Settings(environment="production").cors_origins == [
        "https://advanced-code-garage-rgke.vercel.app"
    ]
    configured = Settings(
        environment="production",
        frontend_urls=(
            "http://localhost:3000,https://preview-abc.vercel.app,"
            "https://advanced-code-garage.vercel.app"
        ),
    )
    assert configured.cors_origins == [
        "https://preview-abc.vercel.app",
        "https://advanced-code-garage.vercel.app",
    ]
    with pytest.raises(ValueError, match="explicit origins"):
        Settings(environment="production", frontend_urls="*").cors_origins


def test_cors_middleware_does_not_trust_unlisted_preview_origins(client):
    approved = "https://advanced-code-garage-rgke.vercel.app"
    for origin in (
        approved,
        "https://some-other-project.vercel.app",
        "https://preview.vercel.app.attacker.tld",
        "null",
    ):
        response = client.options(
            "/",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
        )
        if origin == approved:
            assert response.headers.get("access-control-allow-origin") == approved
        else:
            assert "access-control-allow-origin" not in response.headers


@pytest.mark.asyncio
async def test_failed_validation_is_not_cached(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key"})

    monkeypatch.setattr(
        "app.services.ai_integration.httpx.AsyncClient",
        lambda *a, **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    service = AIIntegrationService(repo=FakeAIKeysRepository())
    result = await service.save_and_validate("u1", "groq", "bad-key", None)
    assert result.status == "error"
    assert SessionModelCache.get("u1:groq") is None


@pytest.mark.asyncio
async def test_unrecognized_postgres_role_is_denied():
    with pytest.raises(HTTPException) as error:
        await require_authenticated({"sub": "user-1", "role": "anon"})
    assert error.value.status_code == 403
