from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app.core.supabase as supabase
from app.api.v1.admin.route import (
    _still_admin,
    get_admin_repo,
    get_admin_users_service,
    get_ops_service,
    get_sentinel_service,
)
from app.api.v1.auth.route import get_admin_users_service as auth_get_admin_users_service
from app.core.auth import require_admin, require_authenticated
from app.main import app
from app.repositories.admin_repo import AdminRepository
from app.services.admin_users import AdminUsersService
from app.services.ops_state import OpsStateService, get_ops_service as get_global_ops_service
from app.services.sentinel import SentinelService

from tests.fakes import (
    FakeAdminRepository,
    FakeAIKeysRepository,
    FakeAgentLogsRepository,
)


def _authed_user():
    return {"sub": "test-user", "role": "authenticated", "email": "tester@example.com"}


def _admin_user():
    return {"sub": "admin-user", "role": "authenticated", "email": "admin@example.com", "app_metadata": {"role": "admin"}}


@pytest.fixture()
def admin_fakes():
    return {
        "admin_repo": FakeAdminRepository(),
        "ai_keys": FakeAIKeysRepository(),
        "agent_logs": FakeAgentLogsRepository(),
    }


@pytest.fixture()
def admin_client(admin_fakes):
    def override_admin_repo() -> AdminRepository:
        return admin_fakes["admin_repo"]

    def override_ai_keys() -> FakeAIKeysRepository:
        return admin_fakes["ai_keys"]

    def override_agent_logs() -> FakeAgentLogsRepository:
        return admin_fakes["agent_logs"]

    def override_ops_service() -> OpsStateService:
        return OpsStateService(repo=admin_fakes["admin_repo"])

    def override_sentinel_service() -> SentinelService:
        return SentinelService(
            repo=admin_fakes["admin_repo"],
            ai_keys=admin_fakes["ai_keys"],
            logs=admin_fakes["agent_logs"],
            ops=OpsStateService(repo=admin_fakes["admin_repo"]),
        )

    class FakeAdminUsersService:
        async def list_users(self):
            return [
                {
                    "id": "admin-user",
                    "email": "admin@example.com",
                    "created_at": "2024-01-01T00:00:00Z",
                    "confirmed": True,
                    "banned_until": None,
                    "admin": True,
                    "last_sign_in_at": "2024-01-01T00:00:00Z",
                },
                {
                    "id": "regular-user",
                    "email": "user@example.com",
                    "created_at": "2024-01-01T00:00:00Z",
                    "confirmed": True,
                    "banned_until": None,
                    "admin": False,
                    "last_sign_in_at": "2024-01-01T00:00:00Z",
                },
            ]

        async def get_user(self, user_id):
            for row in await self.list_users():
                if row["id"] == user_id:
                    return {
                        "id": row["id"],
                        "app_metadata": {"role": "admin" if row["admin"] else None},
                        "banned_until": row["banned_until"],
                    }
            return {}

        async def set_identity(self, user_id, *, email=None, new_password=None):
            payload = {}
            if email:
                payload["email"] = email
            if new_password:
                payload["password"] = new_password
            return payload

        async def suspend(self, user_id, duration_minutes):
            pass

        async def reactivate(self, user_id):
            pass

    app.dependency_overrides[get_admin_repo] = override_admin_repo
    app.dependency_overrides[get_ops_service] = override_ops_service
    app.dependency_overrides[get_global_ops_service] = override_ops_service
    app.dependency_overrides[get_sentinel_service] = override_sentinel_service
    app.dependency_overrides[get_admin_users_service] = lambda: FakeAdminUsersService()
    app.dependency_overrides[auth_get_admin_users_service] = lambda: FakeAdminUsersService()
    app.dependency_overrides[require_admin] = _admin_user
    app.dependency_overrides[require_authenticated] = _authed_user

    yield TestClient(app)
    app.dependency_overrides.clear()


class TestAdminState:
    def test_get_state(self, admin_client):
        resp = admin_client.get("/api/v1/admin/state")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "running"
        assert "toggles" in data

    def test_set_state_admin(self, admin_client):
        resp = admin_client.post("/api/v1/admin/state", json={"status": "maintenance", "message": "Under maintenance"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "maintenance"
        assert data["message"] == "Under maintenance"

    def test_set_toggle(self, admin_client):
        resp = admin_client.post("/api/v1/admin/toggles/swarm", json={"enabled": False})
        assert resp.status_code == 200
        data = resp.json()
        assert data["toggles"]["swarm"] is False

    def test_set_toggle_invalid(self, admin_client):
        resp = admin_client.post("/api/v1/admin/toggles/invalid", json={"enabled": True})
        assert resp.status_code == 400


class TestAdminProviders:
    def test_provider_usage(self, admin_client, admin_fakes):
        admin_fakes["admin_repo"].provider_metrics["openrouter"] = {
            "provider": "openrouter",
            "status": "active",
            "message": "Healthy.",
            "model_count": 10,
            "tokens_used": 0,
            "balance_available": None,
            "checked_at": "2024-01-01T00:00:00Z",
        }
        resp = admin_client.get("/api/v1/admin/providers/usage")
        assert resp.status_code == 200
        data = resp.json()
        assert "providers" in data
        assert len(data["providers"]) > 0
        openrouter = next(p for p in data["providers"] if p["provider"] == "openrouter")
        assert openrouter["status"] == "active"
        assert openrouter["model_count"] == 10


class TestAdminSentinel:
    def test_sentinel_run(self, admin_client):
        resp = admin_client.post("/api/v1/admin/sentinel/run")
        assert resp.status_code == 200
        data = resp.json()
        assert "events_added" in data
        assert "discussion_added" in data

    def test_sentinel_snapshot(self, admin_client):
        resp = admin_client.get("/api/v1/admin/sentinel/snapshot")
        assert resp.status_code == 200
        data = resp.json()
        assert "running" in data
        assert "events" in data
        assert "discussion" in data

    def test_sentinel_events(self, admin_client, admin_fakes):
        admin_fakes["admin_repo"].events.append({
            "id": "1", "created_at": "2024-01-01T00:00:00Z", "status": "open",
            "title": "Test", "message": "msg", "severity": "error", "scope": "provider",
            "agent": "Sentinel", "suggested_fix": "fix", "auto_fix_report": ""
        })
        resp = admin_client.get("/api/v1/admin/sentinel/events")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["title"] == "Test"

    def test_sentinel_discussion(self, admin_client, admin_fakes):
        admin_fakes["admin_repo"].discussion.append({
            "id": 1, "created_at": "2024-01-01T00:00:00Z", "agent": "Test", "message": "Hello"
        })
        resp = admin_client.get("/api/v1/admin/sentinel/discussion")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["message"] == "Hello"


class TestAdminUsers:
    @pytest.mark.asyncio
    async def test_list_users_normalizes_missing_email(self):
        class Bootstrap:
            async def _list_users(self):
                return [{"id": "phone-user", "email": None, "app_metadata": None}]

        rows = await AdminUsersService(bootstrap=Bootstrap()).list_users()
        assert rows == [
            {
                "id": "phone-user",
                "email": "",
                "created_at": None,
                "confirmed": False,
                "banned_until": None,
                "admin": False,
                "last_sign_in_at": None,
            }
        ]

    def test_list_users(self, admin_client):
        resp = admin_client.get("/api/v1/admin/users")
        assert resp.status_code == 200
        data = resp.json()
        assert "users" in data
        assert len(data["users"]) == 2
        admin = next(u for u in data["users"] if u["admin"])
        assert admin["email"] == "admin@example.com"

    def test_suspend_user(self, admin_client):
        resp = admin_client.post("/api/v1/admin/users/regular-user/suspend", json={"duration_minutes": 60})
        assert resp.status_code == 200
        assert resp.json()["suspended"] is True

    def test_reactivate_user(self, admin_client):
        resp = admin_client.post("/api/v1/admin/users/regular-user/reactivate")
        assert resp.status_code == 200
        assert resp.json()["suspended"] is False

    def test_update_account(self, admin_client):
        resp = admin_client.post("/api/v1/admin/account", json={"email": "new@example.com", "new_password": "newpass123"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["user_id"] == "admin-user"
        assert "email changed" in data["message"]
        assert "password changed" in data["message"]


class TestStillAdminMetadata:
    class _Ops:
        async def ensure_available(self, feature=None):
            return None

    @pytest.mark.asyncio
    async def test_empty_current_metadata_does_not_restore_jwt_role(self):
        class Users:
            async def get_user(self, user_id):
                return {"id": user_id, "app_metadata": {}}

        jwt_user = {
            "sub": "stream-subject-xyz",
            "role": "authenticated",
            "app_metadata": {"role": "admin"},
        }
        assert await _still_admin(None, jwt_user, Users(), self._Ops()) is False

    @pytest.mark.asyncio
    async def test_unchanged_admin_metadata_still_passes(self):
        class Users:
            async def get_user(self, user_id):
                return {"id": user_id, "app_metadata": {"role": "admin"}}

        jwt_user = {
            "sub": "stream-subject-xyz",
            "role": "authenticated",
            "app_metadata": {"role": "admin"},
        }
        assert await _still_admin(None, jwt_user, Users(), self._Ops()) is True


class _MissingSchemaError(Exception):
    code = "PGRST205"


class _MissingSchemaQuery:
    def select(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def order(self, *_args, **_kwargs):
        return self

    def execute(self):
        raise _MissingSchemaError("Could not find table in schema cache")


class _MissingSchemaDB:
    def table(self, _name):
        return _MissingSchemaQuery()


class _MissingColumnError(Exception):
    code = "PGRST204"


class _LegacyInsertQuery:
    def __init__(self, db):
        self.db = db
        self.payload = {}

    def insert(self, payload):
        self.payload = dict(payload)
        return self

    def execute(self):
        self.db.attempts.append(self.payload)
        if "rule_id" in self.payload:
            raise _MissingColumnError("Could not find column in schema cache")
        return SimpleNamespace(data=[{"id": "legacy-event", **self.payload}])


class _LegacyInsertDB:
    def __init__(self):
        self.attempts = []

    def table(self, _name):
        return _LegacyInsertQuery(self)


class TestAdminSchemaFallbacks:
    @pytest.mark.asyncio
    async def test_missing_admin_tables_return_safe_defaults(self, caplog):
        repo = AdminRepository(db=_MissingSchemaDB())
        state = await repo.get_state()
        assert state["status"] == "maintenance"
        assert state["degraded"] is True
        assert state["warning"]
        assert all(enabled is False for enabled in state["toggles"].values())
        assert await repo.list_provider_metrics() == []
        assert await repo.list_events() == []
        assert await repo.list_discussion() == []
        assert repo.is_degraded is True
        assert "root_cause=missing_table" in caplog.text

    @pytest.mark.asyncio
    async def test_structured_insert_falls_back_to_legacy_columns(self):
        db = _LegacyInsertDB()
        repo = AdminRepository(db=db)
        row = await repo.insert_event({
            "severity": "warn",
            "scope": "system",
            "agent": "Sentinel",
            "title": "Schema fallback",
            "message": "Migration pending",
            "status": "open",
            "rule_id": "test.missing_column",
            "fingerprint": "a" * 64,
            "policy_version": 1,
            "policy_mode": "observe",
            "confidence": 1.0,
            "evidence": [],
        })
        assert row["id"] == "legacy-event"
        assert len(db.attempts) == 2
        assert "rule_id" not in db.attempts[1]
        assert db.attempts[1]["title"] == "Schema fallback"

    def test_ops_endpoint_logs_sanitized_fail_closed_cause(self, admin_client, caplog):
        repo = AdminRepository(db=_MissingSchemaDB())
        app.dependency_overrides[get_ops_service] = lambda: OpsStateService(repo=repo)

        response = admin_client.get("/api/v1/admin/state")

        assert response.status_code == 200
        assert response.json()["status"] == "maintenance"
        assert response.json()["degraded"] is True
        assert "root_cause=missing_table" in caplog.text
        assert "Could not find table in schema cache" not in caplog.text

    def test_ops_endpoint_logs_missing_supabase_env_var(self, admin_client, caplog, monkeypatch):
        settings = SimpleNamespace(
            supabase_url="",
            supabase_service_role_key="",
            supabase_anon_key="",
        )
        monkeypatch.setattr(supabase, "_supabase", None)
        monkeypatch.setattr(supabase, "get_settings", lambda: settings)
        app.dependency_overrides[get_ops_service] = lambda: OpsStateService(
            repo=AdminRepository()
        )

        response = admin_client.get("/api/v1/admin/state")

        assert response.status_code == 200
        assert response.json()["status"] == "maintenance"
        assert "root_cause=missing_supabase_url" in caplog.text
        assert "SUPABASE_URL must be set" not in caplog.text

    def test_provider_metrics_failure_returns_json_defaults(self, admin_client, admin_fakes):
        class MissingMetricsRepo(FakeAdminRepository):
            async def list_provider_metrics(self):
                raise _MissingSchemaError("Could not find table in schema cache")

        admin_fakes["admin_repo"] = MissingMetricsRepo()
        response = admin_client.get("/api/v1/admin/providers/usage")
        assert response.status_code == 200
        assert response.json()["providers"]
        assert response.json()["degraded"] is True
        assert response.json()["warning"]

    def test_missing_sentinel_tables_return_valid_json(self, admin_client, admin_fakes):
        class MissingSentinelRepo(FakeAdminRepository):
            async def list_events(self, limit=100):
                raise _MissingSchemaError("Could not find table in schema cache")

            async def list_discussion(self, limit=100):
                raise _MissingSchemaError("Could not find table in schema cache")

        admin_fakes["admin_repo"] = MissingSentinelRepo()
        events = admin_client.get("/api/v1/admin/sentinel/events")
        snapshot = admin_client.get("/api/v1/admin/sentinel/snapshot")
        assert events.status_code == 200
        assert events.json() == []
        assert snapshot.status_code == 200
        assert snapshot.json()["events"] == []
        assert snapshot.json()["discussion"] == []
        assert snapshot.json()["degraded"] is True

    def test_repo_fallback_is_visible_in_sentinel_snapshot(self, admin_client):
        repo = AdminRepository(db=_MissingSchemaDB())
        app.dependency_overrides[get_admin_repo] = lambda: repo
        app.dependency_overrides[get_sentinel_service] = lambda: SimpleNamespace(
            repo=repo, running=False, last_run_at=None
        )

        response = admin_client.get("/api/v1/admin/sentinel/snapshot")

        assert response.status_code == 200
        assert response.json()["events"] == []
        assert response.json()["discussion"] == []
        assert response.json()["degraded"] is True
        assert response.json()["warning"]

    def test_sentinel_run_failure_returns_json_degraded_result(self, admin_client):
        class BrokenSentinelService:
            async def run_cycle(self):
                raise RuntimeError("Sentinel storage is unavailable")

        app.dependency_overrides[get_sentinel_service] = lambda: BrokenSentinelService()
        response = admin_client.post("/api/v1/admin/sentinel/run")
        assert response.status_code == 200
        assert response.json()["degraded"] is True
        assert response.json()["events_added"] == 0
