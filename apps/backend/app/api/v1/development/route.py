import asyncio
import json
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials

from app.core.auth import require_authenticated, require_user
from app.core.event_bus import bus
from app.repositories.development import DevelopmentRepository
from app.schemas.development import (
    AgentJoinRequest,
    AgentListOut,
    MessageCreateRequest,
    MessageListOut,
    MessageOut,
    SessionCreateRequest,
    SessionListOut,
    DevelopmentSessionOut,
)
from app.services.development import DevelopmentService

router = APIRouter()

AuthenticatedUser = Annotated[dict, Depends(require_authenticated)]
TOKEN_RECHECK_SECONDS = 60.0
HEARTBEAT_SECONDS = 15.0


def get_development_service() -> DevelopmentService:
    return DevelopmentService(DevelopmentRepository())


def _not_found(exc: LookupError) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


@router.get("/agents", response_model=AgentListOut)
async def list_agents(
    _user: AuthenticatedUser,
    service: DevelopmentService = Depends(get_development_service),
) -> AgentListOut:
    return AgentListOut(agents=service.known_agents())


@router.get("/sessions", response_model=SessionListOut)
async def list_sessions(
    user: AuthenticatedUser,
    service: DevelopmentService = Depends(get_development_service),
) -> SessionListOut:
    rows = await service.list_sessions(user["sub"])
    return SessionListOut(sessions=[DevelopmentSessionOut(**row) for row in rows])


@router.post("/sessions", response_model=DevelopmentSessionOut)
async def create_session(
    payload: SessionCreateRequest,
    user: AuthenticatedUser,
    service: DevelopmentService = Depends(get_development_service),
) -> DevelopmentSessionOut:
    row = await service.create_session(
        user["sub"],
        title=payload.title,
        goal=payload.goal,
        repository_id=payload.repository_id,
        participants=payload.participants,
    )
    return DevelopmentSessionOut(**row)


@router.get("/sessions/{session_id}", response_model=DevelopmentSessionOut)
async def get_session(
    session_id: str,
    user: AuthenticatedUser,
    service: DevelopmentService = Depends(get_development_service),
) -> DevelopmentSessionOut:
    try:
        row = await service.get_session(user["sub"], session_id)
    except LookupError as exc:
        raise _not_found(exc) from exc
    return DevelopmentSessionOut(**row)


@router.post("/sessions/{session_id}/agents", response_model=DevelopmentSessionOut)
async def set_agent(
    session_id: str,
    payload: AgentJoinRequest,
    user: AuthenticatedUser,
    service: DevelopmentService = Depends(get_development_service),
) -> DevelopmentSessionOut:
    try:
        row = await service.join(user["sub"], session_id, payload.agent, payload.join)
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DevelopmentSessionOut(**row)


@router.get("/sessions/{session_id}/messages", response_model=MessageListOut)
async def list_messages(
    session_id: str,
    user: AuthenticatedUser,
    service: DevelopmentService = Depends(get_development_service),
) -> MessageListOut:
    try:
        rows = await service.list_messages(user["sub"], session_id)
    except LookupError as exc:
        raise _not_found(exc) from exc
    return MessageListOut(messages=[MessageOut(**row) for row in rows])


@router.post("/sessions/{session_id}/messages", response_model=MessageListOut)
async def add_message(
    session_id: str,
    payload: MessageCreateRequest,
    user: AuthenticatedUser,
    service: DevelopmentService = Depends(get_development_service),
) -> MessageListOut:
    try:
        rows = await service.add_message(
            user["sub"], session_id, payload.message, payload.kind
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
    return MessageListOut(messages=[MessageOut(**row) for row in rows])


async def _token_valid(token: str | None) -> bool:
    if not token:
        return True
    try:
        await require_user(
            HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
        )
        return True
    except Exception:
        return False


async def _session_stream(session_id: str, owner_id: str, token: str | None):
    queue = await bus.subscribe()
    next_check = time.monotonic() + TOKEN_RECHECK_SECONDS
    try:
        while True:
            try:
                event = await asyncio.wait_for(
                    queue.get(), timeout=HEARTBEAT_SECONDS
                )
            except asyncio.TimeoutError:
                event = None
            now = time.monotonic()
            if event is None or now >= next_check:
                if not await _token_valid(token):
                    break
                next_check = now + TOKEN_RECHECK_SECONDS
            if event is None:
                yield ": keepalive\n\n"
                continue
            if event.get("owner_id") != owner_id:
                continue
            if event.get("session_id") != session_id:
                continue
            yield f"data: {json.dumps(event.get('message'))}\n\n"
    finally:
        await bus.unsubscribe(queue)


@router.get("/sessions/{session_id}/stream")
async def stream_session(
    session_id: str,
    request: Request,
    user: AuthenticatedUser,
    service: DevelopmentService = Depends(get_development_service),
) -> StreamingResponse:
    try:
        session = await service.get_session(user["sub"], session_id)
    except LookupError as exc:
        raise _not_found(exc) from exc
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else None
    return StreamingResponse(
        _session_stream(str(session["id"]), user["sub"], token),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-store, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
