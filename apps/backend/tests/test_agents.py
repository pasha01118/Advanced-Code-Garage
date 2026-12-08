def test_swarm_returns_roster_and_persistent_mode(client):
    res = client.get("/api/v1/agents/swarm")
    assert res.status_code == 200
    body = res.json()
    assert len(body["active_agents"]) == 4
    assert body["system_mode"] == "AI-Man"
    assert body["security_gate"] == "Active"


def test_mode_update_is_persisted_across_reads(client):
    res = client.post("/api/v1/agents/mode", json={"mode": "Autonomous"})
    assert res.status_code == 200
    assert res.json()["system_mode"] == "Autonomous"

    res = client.get("/api/v1/agents/swarm")
    assert res.json()["system_mode"] == "Autonomous"


def test_swarm_requires_authentication(bare_client):
    assert bare_client.get("/api/v1/agents/swarm").status_code == 401


def test_swarm_mode_storage_failure_returns_degraded_roster(client):
    from app.main import app
    from app.routers.agents import get_mode_service

    class BrokenModeService:
        async def get(self):
            raise RuntimeError("storage unavailable")

    app.dependency_overrides[get_mode_service] = lambda: BrokenModeService()
    response = client.get("/api/v1/agents/swarm")

    assert response.status_code == 200
    assert response.json()["system_mode"] == "AI-Man"
    assert response.json()["degraded"] is True
    assert response.json()["warning"]


def test_mode_rejects_invalid_value(client):
    res = client.post("/api/v1/agents/mode", json={"mode": "chaotic"})
    assert res.status_code == 422


def test_mode_requires_auth(bare_client, fakes):
    res = bare_client.post("/api/v1/agents/mode", json={"mode": "Manual"})
    assert res.status_code == 401
    assert fakes["modes"].value == "AI-Man"