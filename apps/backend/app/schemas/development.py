from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class AgentOut(BaseModel):
    name: str
    role: str


class AgentListOut(BaseModel):
    agents: list[AgentOut]


class DevelopmentSessionOut(BaseModel):
    id: str
    title: str
    goal: str
    repository_id: str | None = None
    status: str
    participants: list[str] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SessionListOut(BaseModel):
    sessions: list[DevelopmentSessionOut]


class SessionCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=4000)
    repository_id: str | None = None
    participants: list[str] = Field(default_factory=list, max_length=10)


class AgentJoinRequest(BaseModel):
    agent: str = Field(min_length=1, max_length=120)
    join: bool = True


class MessageCreateRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    kind: Literal["chat", "task"] = "chat"


class MessageOut(BaseModel):
    id: str
    session_id: str
    author: str
    role: str
    kind: str
    message: str
    created_at: datetime | None = None


class MessageListOut(BaseModel):
    messages: list[MessageOut]
