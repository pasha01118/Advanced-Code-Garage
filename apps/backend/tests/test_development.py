import asyncio
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.api.v1.development.route import get_development_service
from app.core.event_bus import bus
from app.main import app
from app.services.development import DevelopmentService


class FakeDevelopmentRepository:
    def __init__(self) -> None:
        self.sessions: dict[str, dict] = {}
        self.messages: dict[str, list[dict]] = {}
        self._session_id = 0
        self._message_id = 0

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    async def create_session(self, owner_id: str, row: dict) -> dict:
        self._session_id += 1
        session = {
            "id": f"session-{self._session_id}",
            "owner_id": owner_id,
            "created_at": self._now(),
            "updated_at": self._now(),
            **row,
        }
        self.sessions[session["id"]] = session
        self.messages[session["id"]] = []
        return dict(session)

    async def get_session(self, session_id: str, owner_id: str | None = None) -> dict | None:
        row = self.sessions.get(session_id)
        if row is None or (owner_id is not None and row["owner_id"] != owner_id):
            return None
        return dict(row)

    async def list_sessions(self, owner_id: str, limit: int = 100) -> list[dict]:
        return [
            dict(row)
            for row in reversed(list(self.sessions.values()))
            if row["owner_id"] == owner_id
        ][:limit]

    async def update_session(
        self, session_id: str, owner_id: str, fields: dict
    ) -> dict | None:
        row = await self.get_session(session_id, owner_id)
        if row is None:
            return None
        self.sessions[session_id].update(fields)
        return dict(self.sessions[session_id])

    async def add_message(
        self, session_id: str, author: str, role: str, kind: str, message: str
    ) -> dict:
        self._message_id += 1
        row = {
            "id": f"message-{self._message_id}",
            "session_id": session_id,
            "author": author,
            "role": role,
            "kind": kind,
            "message": message,
            "created_at": self._now(),
        }
        self.messages.setdefault(session_id, []).append(row)
        return dict(row)

    async def list_messages(self, session_id: str, limit: int = 200) -> list[dict]:
        return [dict(row) for row in self.messages.get(session_id, [])][:limit]


@pytest.fixture()
def dev_client(client: TestClient):
    fake = FakeDevelopmentRepository()
    app.dependency_overrides[get_development_service] = lambda: DevelopmentService(fake)
    return client, fake


def _create(client: TestClient, **overrides) -> dict:
    payload = {
        "title": "Add onboarding",
        "goal": "Ship a working onboarding flow",
        "participants": ["planner", "builder", "reviewer"],
        **overrides,
    }
    response = client.post("/api/v1/development/sessions", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def test_agents_are_a_fixed_catalog(dev_client):
    client, _fake = dev_client
    response = client.get("/api/v1/development/agents")
    assert response.status_code == 200
    assert [agent["name"] for agent in response.json()["agents"]] == [
        "planner",
        "builder",
        "reviewer",
    ]


def test_create_session_filters_unknown_agents_and_scopes_owner(dev_client):
    client, fake = dev_client
    session = _create(client, participants=["planner", "bogus", "planner"])
    assert session["participants"] == ["planner"]
    assert session["status"] == "discussing"

    own = client.get("/api/v1/development/sessions")
    assert [row["id"] for row in own.json()["sessions"]] == [session["id"]]

    foreign = asyncio.run(fake.create_session("someone-else", {
        "title": "Foreign",
        "goal": "Not yours",
        "status": "draft",
        "participants": [],
    }))
    assert client.get(
        f"/api/v1/development/sessions/{foreign['id']}"
    ).status_code == 404


def test_join_and_leave_agent(dev_client):
    client, _fake = dev_client
    session = _create(client, participants=[])
    base = f"/api/v1/development/sessions/{session['id']}/agents"

    joined = client.post(base, json={"agent": "builder", "join": True})
    assert joined.status_code == 200
    assert joined.json()["participants"] == ["builder"]

    left = client.post(base, json={"agent": "builder", "join": False})
    assert left.json()["participants"] == []
    assert left.json()["status"] == "draft"

    unknown = client.post(base, json={"agent": "stranger", "join": True})
    assert unknown.status_code == 400


def test_task_discussion_records_plan_and_marks_done(dev_client):
    client, fake = dev_client
    session = _create(client)
    response = client.post(
        f"/api/v1/development/sessions/{session['id']}/messages",
        json={"message": "TASK: add email login", "kind": "task"},
    )
    assert response.status_code == 200
    messages = response.json()["messages"]
    assert [message["author"] for message in messages] == [
        "You",
        "Planner",
        "Builder",
        "Reviewer",
        "system",
    ]
    assert "Plan for: add email login" in messages[1]["message"]
    assert messages[-1]["message"].endswith("Status: done.")

    status = client.get(f"/api/v1/development/sessions/{session['id']}")
    assert status.json()["status"] == "done"

    stored = asyncio.run(fake.list_messages(session["id"]))
    assert [row["id"] for row in stored[-len(messages):]] == [
        row["id"] for row in messages
    ]


def test_chat_gets_one_reply_per_joined_agent(dev_client):
    client, _fake = dev_client
    session = _create(client, participants=["planner", "builder"])
    response = client.post(
        f"/api/v1/development/sessions/{session['id']}/messages",
        json={"message": "What should we change first?"},
    )
    messages = response.json()["messages"]
    assert [message["author"] for message in messages] == [
        "You",
        "Planner",
        "Builder",
    ]
    assert all(message["kind"] == "chat" for message in messages)


@pytest.mark.asyncio()
async def test_bus_events_are_owner_scoped(dev_client):
    client, _fake = dev_client
    session = _create(client, participants=["planner"])
    queue = await bus.subscribe()
    try:
        response = client.post(
            f"/api/v1/development/sessions/{session['id']}/messages",
            json={"message": "hello", "kind": "chat"},
        )
        assert response.status_code == 200
        events = []
        while not queue.empty():
            events.append(queue.get_nowait())
    finally:
        await bus.unsubscribe(queue)

    assert events
    assert all(event["owner_id"] == "test-user" for event in events)
    assert all(event["session_id"] == session["id"] for event in events)
    assert events[0]["message"]["author"] == "You"
