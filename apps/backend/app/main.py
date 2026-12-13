import asyncio
import hmac
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from postgrest.exceptions import APIError as PostgrestAPIError

from app.core.config import get_settings
from app.core.supabase import SupabaseConfigurationError
from app.core.storage_diagnostics import storage_failure_reason
from app.services.github_app import GitHubNotConfigured
from app.services.ops_state import require_service
from app.services.project import cancel_pipeline_tasks
from app.services.sentinel_runtime import get_sentinel_service

logger = logging.getLogger(__name__)

settings = get_settings()

_sentinel_task: asyncio.Task | None = None


async def _sentinel_loop():
    service = get_sentinel_service()
    interval = settings.sentinel_interval_seconds
    while True:
        try:
            await service.run_cycle()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Sentinel cycle failed")
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _sentinel_task
    # Vercel Functions are per-request; a task started here would be killed
    # with the invocation and duplicated across concurrent instances.
    if not settings.is_serverless:
        _sentinel_task = asyncio.create_task(_sentinel_loop())
    try:
        yield
    finally:
        if _sentinel_task is not None:
            _sentinel_task.cancel()
            try:
                await _sentinel_task
            except asyncio.CancelledError:
                pass
            _sentinel_task = None
        cancel_pipeline_tasks()


app = FastAPI(
    title="Advanced Code Garage API",
    description="Autonomous Multi-Agent Developer Ecosystem Backend",
    version="1.0.0",
    lifespan=lifespan,
)


@app.exception_handler(PostgrestAPIError)
async def postgrest_error_handler(request: Request, exc: PostgrestAPIError) -> JSONResponse:
    """Keep PostgREST failures typed and safe instead of leaking SQL/schema data."""
    logger.warning(
        "Supabase storage unavailable on %s (root_cause=%s)",
        request.url.path,
        storage_failure_reason(exc),
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "detail": "Database service is temporarily unavailable.",
            "code": "storage_unavailable",
            "degraded": True,
        },
        headers={"Retry-After": "5"},
    )


@app.exception_handler(SupabaseConfigurationError)
async def supabase_configuration_error_handler(
    request: Request, exc: SupabaseConfigurationError
) -> JSONResponse:
    logger.error(
        "Supabase storage unavailable on %s (root_cause=%s)",
        request.url.path,
        storage_failure_reason(exc),
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "detail": "Database service is not configured.",
            "code": "storage_unavailable",
            "degraded": True,
        },
    )


@app.exception_handler(GitHubNotConfigured)
async def github_configuration_error_handler(
    request: Request, exc: GitHubNotConfigured
) -> JSONResponse:
    logger.warning("GitHub App is not configured for %s", request.url.path)
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "detail": "GitHub integration is not configured.",
            "code": "upstream_unavailable",
            "degraded": True,
        },
    )


@app.exception_handler(httpx.HTTPStatusError)
async def upstream_status_error_handler(
    request: Request, exc: httpx.HTTPStatusError
) -> JSONResponse:
    logger.warning(
        "Upstream returned an error on %s (status %s)",
        request.url.path,
        exc.response.status_code,
    )
    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={
            "detail": "An upstream service returned an error.",
            "code": "upstream_rejected",
            "degraded": True,
        },
    )


@app.exception_handler(httpx.RequestError)
async def upstream_request_error_handler(request: Request, exc: httpx.RequestError) -> JSONResponse:
    # Do not log the exception string: upstream URLs can contain API keys.
    logger.warning(
        "Upstream request failed on %s (root_cause=%s)",
        request.url.path,
        storage_failure_reason(exc),
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "detail": "A required upstream service is temporarily unavailable.",
            "code": "upstream_unavailable",
            "degraded": True,
        },
        headers={"Retry-After": "5"},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return a stable JSON error body without exposing internals or secrets."""
    logger.error("Unhandled API exception on %s (%s)", request.url.path, type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "detail": "An unexpected server error occurred.",
            "code": "internal_error",
        },
    )


# Allow only explicitly configured origins. Preview deployments must be added
# by exact origin rather than trusted through a broad *.vercel.app regex.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.get("/")
async def root():
    return {
        "system": "Advanced Code Garage",
        "status": "Online",
        "message": "Backend API is running. Agent Swarm ready."
    }


@app.get("/health")
async def health_check():
    return {"status": "healthy", "agents": "active"}


@app.get("/api/cron/sentinel", include_in_schema=False)
async def sentinel_cron(authorization: str | None = Header(default=None)):
    """Scheduled replacement for the background Sentinel loop on serverless.

    Vercel Cron sends the configured CRON_SECRET as a bearer token. The route is
    excluded from OpenAPI because it is infrastructure-only and the published
    contract must stay identical across both deployment targets.
    """
    if not settings.cron_secret:
        raise HTTPException(status_code=503, detail="Cron secret is not configured")
    expected = f"Bearer {settings.cron_secret}"
    if not authorization or not hmac.compare_digest(
        authorization.encode(), expected.encode()
    ):
        raise HTTPException(status_code=401, detail="Unauthorized")
    result = await get_sentinel_service().run_cycle()
    return {"status": "ok", **result}


# Import Routers
from app.routers.agents import router as agents_router  # noqa: E402
from app.api.v1.development.route import router as development_router  # noqa: E402
from app.api.v1.logs.route import router as logs_router  # noqa: E402
from app.api.v1.projects.route import router as projects_router  # noqa: E402
from app.api.v1.ai.route import router as ai_router  # noqa: E402
from app.api.v1.auth.route import router as auth_router  # noqa: E402
from app.api.v1.admin.route import router as admin_router  # noqa: E402
from app.api.v1.notifications.route import router as notifications_router  # noqa: E402
from app.api.v1.preferences.route import router as preferences_router  # noqa: E402
from app.api.v1.terminal.route import router as terminal_router  # noqa: E402
from app.api.v1.workspace.route import router as workspace_router  # noqa: E402
from app.api.v1.github.route import router as github_router  # noqa: E402
from app.api.v1.repositories.route import router as repositories_router  # noqa: E402
from app.api.v1.secrets.route import router as secrets_router  # noqa: E402

app.include_router(agents_router)
app.include_router(
    development_router,
    prefix='/api/v1/development',
    tags=['development'],
)
app.include_router(
    logs_router,
    prefix='/api/v1/logs',
    tags=['logs'],
    dependencies=[Depends(require_service("telemetry"))],
)
app.include_router(projects_router, prefix='/api/v1/projects', tags=['projects'])
app.include_router(
    ai_router,
    prefix='/api/v1/ai',
    tags=['ai'],
    dependencies=[Depends(require_service("ai_routing"))],
)
app.include_router(auth_router, prefix='/api/v1/auth', tags=['auth'])
app.include_router(admin_router, prefix='/api/v1/admin', tags=['admin'])
app.include_router(
    notifications_router,
    prefix='/api/v1/notifications',
    tags=['notifications'],
)
app.include_router(
    preferences_router,
    prefix='/api/v1/preferences',
    tags=['preferences'],
)
app.include_router(
    terminal_router,
    prefix='/api/v1/terminal',
    tags=['terminal'],
    dependencies=[Depends(require_service("telemetry"))],
)
app.include_router(workspace_router, prefix='/api/v1/workspace', tags=['workspace'])
app.include_router(github_router, prefix='/api/v1/github', tags=['github'])
app.include_router(repositories_router, prefix='/api/v1/repositories', tags=['repositories'])
app.include_router(secrets_router, prefix='/api/v1/secrets', tags=['secrets'])
