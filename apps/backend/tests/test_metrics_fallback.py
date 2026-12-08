from app.api.v1.workspace.route import get_workspace_service
from app.main import app
from app.repositories.admin_repo import AdminRepository
from app.services.audit import AuditService
from app.services.mode import ModeService
from app.services.notifications import NotificationService
from app.services.ops_state import OpsStateService
from app.services.workspace import WorkspaceService


class _MissingSchemaError(Exception):
    code = "PGRST205"


class _MissingSchemaQuery:
    def select(self, *_args, **_kwargs):
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def execute(self):
        raise _MissingSchemaError("Could not find table in schema cache")


class _MissingSchemaDB:
    def table(self, _name):
        return _MissingSchemaQuery()


def test_workspace_metrics_returns_valid_json_fallback_on_storage_error(client):
    class BrokenMetricsService:
        async def metrics(self, owner_id):
            raise RuntimeError("PostgREST relation missing")

    app.dependency_overrides[get_workspace_service] = lambda: BrokenMetricsService()

    response = client.get("/api/v1/workspace/metrics")
    assert response.status_code == 200
    data = response.json()
    assert data["degraded"] is True
    assert data["app_status"] == "unavailable"
    assert data["projects_total"] == 0
    assert data["projects_recent"] == []
    assert data["warning"]


def test_workspace_metrics_marks_partial_sentinel_storage_fallback(client, fakes):
    service = WorkspaceService(
        projects=fakes["projects"],
        templates=fakes["templates"],
        logs=fakes["logs"],
        ai_keys=fakes["ai_keys"],
        notifications=NotificationService(repo=fakes["notifications"]),
        ops=OpsStateService(repo=fakes["admin"]),
        admin=AdminRepository(db=_MissingSchemaDB()),
        modes=ModeService(
            repo=fakes["modes"],
            audit=AuditService(audit=fakes["audit"]),
        ),
    )
    app.dependency_overrides[get_workspace_service] = lambda: service

    response = client.get("/api/v1/workspace/metrics")

    assert response.status_code == 200
    data = response.json()
    assert data["projects_total"] == 0
    assert data["app_status"] == "running"
    assert data["sentinel_open"] == 0
    assert data["degraded"] is True
    assert data["warning"]
