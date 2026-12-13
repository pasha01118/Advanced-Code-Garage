import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError as PostgrestAPIError

from app.api.v1.github.route import get_github_app_service
from app.api.v1.preferences.route import get_preferences_service
from app.api.v1.terminal.route import get_terminal_service
from app.core.auth import require_admin
from app.main import app
from app.services.ai_integration import AIIntegrationService, SessionModelCache
from app.services.vault import VaultService, get_vault_service
from tests.fakes import FakeAIKeysRepository


class _BrokenPreferences:
    async def get(self, _owner_id):
        raise RuntimeError("secret-value must not be returned")


class _PostgrestFailure:
    async def get(self, _owner_id):
        raise PostgrestAPIError(
            {"code": "PGRST205", "message": "private schema details must not be returned"}
        )


def test_unhandled_exception_returns_sanitized_json(client):
    app.dependency_overrides[get_preferences_service] = lambda: _BrokenPreferences()

    response = TestClient(app, raise_server_exceptions=False).get("/api/v1/preferences/")

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {
        "detail": "An unexpected server error occurred.",
        "code": "internal_error",
    }
    assert "secret-value" not in response.text


def test_postgrest_failure_is_a_degraded_service_response(client, caplog):
    app.dependency_overrides[get_preferences_service] = lambda: _PostgrestFailure()

    response = TestClient(app, raise_server_exceptions=False).get("/api/v1/preferences/")

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Database service is temporarily unavailable.",
        "code": "storage_unavailable",
        "degraded": True,
    }
    assert "private schema" not in response.text
    assert "root_cause=missing_table" in caplog.text
    assert "private schema details" not in caplog.text


@pytest.mark.asyncio
async def test_malformed_provider_response_becomes_validation_error(monkeypatch):
    from app.services import ai_integration

    real_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(
        lambda _request: httpx.Response(200, text="not-json")
    )
    monkeypatch.setattr(
        ai_integration.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(
            transport=transport, timeout=kwargs.get("timeout")
        ),
    )
    SessionModelCache.clear()

    result = await AIIntegrationService(repo=FakeAIKeysRepository()).save_and_validate(
        "user-1", "groq", "test-provider-key", None
    )

    assert result.status == "error"
    assert result.models == []
    assert "test-provider-key" not in result.message
    assert SessionModelCache.get("user-1:groq") is None


def test_external_provider_transport_failure_is_safe_json(client):
    class _BrokenGitHubRepo:
        async def list_installations(self):
            raise httpx.ConnectError("private upstream URL must not be returned")

    class _GitHubService:
        repo = _BrokenGitHubRepo()

    app.dependency_overrides[get_github_app_service] = lambda: _GitHubService()
    app.dependency_overrides[require_admin] = lambda: {
        "sub": "admin-user",
        "role": "authenticated",
        "app_metadata": {"role": "admin"},
    }

    response = TestClient(app, raise_server_exceptions=False).get(
        "/api/v1/github/installations"
    )

    assert response.status_code == 503
    assert response.json()["code"] == "upstream_unavailable"
    assert response.json()["degraded"] is True
    assert "private upstream URL" not in response.text


def test_secret_audit_read_degrades_after_owner_check(client):
    class _BrokenSecretAuditRepo:
        async def get(self, secret_id, owner_id):
            assert secret_id == "secret-1"
            assert owner_id == "test-user"
            return {"id": secret_id}

        async def list_access(self, _secret_id):
            raise RuntimeError("audit storage unavailable")

    app.dependency_overrides[get_vault_service] = lambda: VaultService(repo=_BrokenSecretAuditRepo())

    response = client.get("/api/v1/secrets/secret-1/audit")

    assert response.status_code == 200
    assert response.json()["entries"] == []
    assert response.json()["degraded"] is True
    assert response.json()["warning"]


def test_external_provider_status_error_is_safe_json(client):
    class _BrokenGitHubRepo:
        async def list_installations(self):
            request = httpx.Request("GET", "https://upstream.invalid/resource?key=private")
            response = httpx.Response(502, request=request)
            raise httpx.HTTPStatusError("private upstream response", request=request, response=response)

    class _GitHubService:
        repo = _BrokenGitHubRepo()

    app.dependency_overrides[get_github_app_service] = lambda: _GitHubService()
    app.dependency_overrides[require_admin] = lambda: {
        "sub": "admin-user",
        "role": "authenticated",
        "app_metadata": {"role": "admin"},
    }

    response = TestClient(app, raise_server_exceptions=False).get(
        "/api/v1/github/installations"
    )

    assert response.status_code == 502
    assert response.json()["code"] == "upstream_rejected"
    assert response.json()["degraded"] is True
    assert "private" not in response.text
    assert "upstream.invalid" not in response.text


def test_terminal_optional_reads_return_degraded_empty_lists(client):
    class _BrokenTerminalService:
        async def list_snippets(self, _owner_id):
            raise RuntimeError("storage unavailable")

        async def list_history(self, _owner_id, _limit):
            raise RuntimeError("storage unavailable")

        async def log_history(self, _owner_id, **_filters):
            raise RuntimeError("storage unavailable")

    app.dependency_overrides[get_terminal_service] = lambda: _BrokenTerminalService()

    snippets = client.get("/api/v1/terminal/snippets")
    history = client.get("/api/v1/terminal/history")
    logs = client.get("/api/v1/terminal/logs")

    assert snippets.status_code == 200
    assert snippets.json()["snippets"] == []
    assert snippets.json()["degraded"] is True
    assert snippets.json()["warning"]
    assert history.status_code == 200
    assert history.json()["entries"] == []
    assert history.json()["degraded"] is True
    assert logs.status_code == 200
    assert logs.json()["entries"] == []
    assert logs.json()["degraded"] is True


@pytest.mark.asyncio
async def test_terminal_history_prune_failure_does_not_fail_saved_command():
    from app.services.terminal import TerminalService

    class _PruneFailure:
        async def add(self, owner_id, command):
            return {"id": "1", "owner_id": owner_id, "command": command}

        async def prune(self, _owner_id):
            raise RuntimeError("retention store unavailable")

    row = await TerminalService(history=_PruneFailure()).add_history("user-1", "pytest -q")

    assert row["command"] == "pytest -q"
