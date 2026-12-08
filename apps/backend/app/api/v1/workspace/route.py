import logging
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.v1.projects.route import get_project_service
from app.core.auth import _is_admin, require_authenticated
from app.core.degradation import safe_read
from app.core.storage_diagnostics import storage_failure_reason
from app.schemas.advanced import (
    AuditListOut,
    BulkProjectRequest,
    BulkProjectResultOut,
    MetricsOverviewOut,
    ProjectMetaUpdateRequest,
    ProjectTemplateListOut,
    SearchOut,
)
from app.services.audit import AuditService
from app.services.ops_state import require_service
from app.services.project import ProjectService
from app.services.workspace import WorkspaceService

logger = logging.getLogger(__name__)
router = APIRouter()

AuthenticatedUser = Annotated[dict, Depends(require_authenticated)]


def get_workspace_service() -> WorkspaceService:
    return WorkspaceService()


def get_audit_service() -> AuditService:
    return AuditService()


@router.get("/search", response_model=SearchOut)
async def search_workspace(
    user: AuthenticatedUser,
    q: str = Query(default="", max_length=120),
    service: WorkspaceService = Depends(get_workspace_service),
) -> SearchOut:
    return SearchOut(results=await service.search(str(user.get("sub")), q))


@router.get("/templates", response_model=ProjectTemplateListOut)
async def list_templates(
    user: AuthenticatedUser,
    service: WorkspaceService = Depends(get_workspace_service),
) -> ProjectTemplateListOut:
    return ProjectTemplateListOut(templates=await service.list_templates())


@router.get("/metrics", response_model=MetricsOverviewOut)
async def workspace_metrics(
    user: AuthenticatedUser,
    service: WorkspaceService = Depends(get_workspace_service),
) -> MetricsOverviewOut:
    try:
        return MetricsOverviewOut(**await service.metrics(str(user.get("sub"))))
    except Exception as exc:
        # This read-only diagnostics endpoint should remain renderable when an
        # optional Supabase table/provider subsystem is unavailable. Keep the
        # degraded state explicit and do not leak upstream exception details.
        logger.warning(
            "Workspace metrics degraded (root_cause=%s)",
            storage_failure_reason(exc),
        )
        return MetricsOverviewOut(
            projects_total=0,
            projects_by_status={
                "queued": 0,
                "analyzing": 0,
                "delivered": 0,
                "failed": 0,
            },
            projects_recent=[],
            active_agents=0,
            system_mode="unavailable",
            providers_active=0,
            providers_configured=0,
            notifications_unread=0,
            logs_recent=0,
            sentinel_open=0,
            app_status="unavailable",
            degraded=True,
            warning="Metrics storage is unavailable; showing safe defaults.",
        )


@router.get("/audit", response_model=AuditListOut)
async def workspace_audit(
    user: AuthenticatedUser,
    all_users: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    action: Optional[str] = Query(default=None, max_length=80),
    since: Optional[str] = None,
    audit: AuditService = Depends(get_audit_service),
) -> AuditListOut:
    owner_id = None
    if all_users:
        if not _is_admin(user):
            raise HTTPException(status_code=403, detail="Administrator access required.")
    else:
        owner_id = str(user.get("sub"))
    entries, degraded = await safe_read(
        audit.list(owner_id, limit=limit, action=action, since=since),
        [],
        operation="workspace audit log",
    )
    return AuditListOut(
        entries=entries,
        degraded=degraded,
        warning=("Audit log storage is temporarily unavailable." if degraded else None),
    )


@router.patch("/projects/{project_id}")
async def update_project_meta(
    project_id: str,
    req: ProjectMetaUpdateRequest,
    user: AuthenticatedUser,
    service: ProjectService = Depends(get_project_service),
) -> dict:
    row = await service.update_meta(
        str(user.get("sub")),
        project_id,
        req.model_dump(exclude_unset=True),
    )
    return {"id": str(row.get("id") or project_id), "updated": True}


@router.post(
    "/projects/bulk",
    response_model=BulkProjectResultOut,
    dependencies=[Depends(require_service("swarm"))],
)
async def bulk_project_action(
    req: BulkProjectRequest,
    user: AuthenticatedUser,
    service: ProjectService = Depends(get_project_service),
) -> BulkProjectResultOut:
    affected = await service.bulk_action(
        str(user.get("sub")), req.ids, req.action, req.value
    )
    return BulkProjectResultOut(affected=affected, action=req.action)
