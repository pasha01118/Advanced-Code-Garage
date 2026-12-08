import pytest

from app.services.ai_integration import SessionModelCache
from app.services.ops_state import OpsStateService
from app.services.sentinel import SentinelPolicy, SentinelService, PROVIDER_SUGGESTIONS

from tests.fakes import (
    FakeAdminRepository,
    FakeAIKeysRepository,
    FakeAgentLogsRepository,
)


@pytest.fixture()
def sentinel_fakes():
    return {
        "admin_repo": FakeAdminRepository(),
        "ai_keys": FakeAIKeysRepository(),
        "agent_logs": FakeAgentLogsRepository(),
    }


@pytest.fixture()
def sentinel_service(sentinel_fakes):
    return SentinelService(
        repo=sentinel_fakes["admin_repo"],
        ai_keys=sentinel_fakes["ai_keys"],
        logs=sentinel_fakes["agent_logs"],
        ops=OpsStateService(repo=sentinel_fakes["admin_repo"]),
    )


@pytest.fixture()
def guarded_auto_sentinel_service(sentinel_fakes):
    return SentinelService(
        repo=sentinel_fakes["admin_repo"],
        ai_keys=sentinel_fakes["ai_keys"],
        logs=sentinel_fakes["agent_logs"],
        ops=OpsStateService(repo=sentinel_fakes["admin_repo"]),
        policy=SentinelPolicy(
            mode="guarded_auto",
            allowed_actions=frozenset({"flush_cache"}),
        ),
    )


class TestSentinelService:
    @pytest.mark.asyncio
    async def test_scan_providers_healthy(self, sentinel_service, sentinel_fakes):
        sentinel_fakes["ai_keys"].rows[("owner1", "openrouter")] = {
            "owner_id": "owner1", "provider": "openrouter", "status": "active", "model_count": 5
        }
        result = await sentinel_service.run_cycle()
        assert result["events_added"] == 0
        metrics = await sentinel_fakes["admin_repo"].list_provider_metrics()
        openrouter = next(m for m in metrics if m["provider"] == "openrouter")
        assert openrouter["status"] == "active"

    @pytest.mark.asyncio
    async def test_scan_providers_quota(self, sentinel_service, sentinel_fakes):
        sentinel_fakes["ai_keys"].rows[("owner1", "google")] = {
            "owner_id": "owner1", "provider": "google", "status": "quota", "model_count": 3
        }
        result = await sentinel_service.run_cycle()
        assert result["events_added"] >= 1
        events = await sentinel_fakes["admin_repo"].list_events()
        quota_events = [e for e in events if "quota" in e["suggested_fix"].lower()]
        assert len(quota_events) >= 1
        assert "quota" in quota_events[0]["suggested_fix"].lower()
        assert quota_events[0]["owner_id"] == "owner1"

    @pytest.mark.asyncio
    async def test_scan_providers_error(self, sentinel_service, sentinel_fakes):
        sentinel_fakes["ai_keys"].rows[("owner1", "ollama")] = {
            "owner_id": "owner1", "provider": "ollama", "status": "error", "model_count": 0
        }
        result = await sentinel_service.run_cycle()
        assert result["events_added"] >= 1
        events = await sentinel_fakes["admin_repo"].list_events()
        error_events = [e for e in events if "rejected" in e["suggested_fix"].lower()]
        assert len(error_events) >= 1
        assert error_events[0]["owner_id"] == "owner1"

    @pytest.mark.asyncio
    async def test_scan_logs_errors(self, sentinel_service, sentinel_fakes):
        await sentinel_fakes["agent_logs"].add("error", "TestAgent", "Something failed")
        await sentinel_fakes["agent_logs"].add("info", "TestAgent", "Normal log")
        result = await sentinel_service.run_cycle()
        assert result["events_added"] >= 1
        events = await sentinel_fakes["admin_repo"].list_events()
        log_events = [e for e in events if "log" in e["title"].lower()]
        assert len(log_events) >= 1

    @pytest.mark.asyncio
    async def test_auto_heal_flush_cache(self, guarded_auto_sentinel_service, sentinel_fakes):
        event = await sentinel_fakes["admin_repo"].insert_event({
            "severity": "warn", "scope": "provider", "agent": "Test",
            "title": "Cache issue", "message": "Stale cache",
            "status": "open", "suggested_fix": "flush_cache", "auto_fix_report": "",
            "owner_id": "owner1", "provider": "google",
        })
        result = await guarded_auto_sentinel_service.run_cycle()
        assert result["discussion_added"] >= 1
        events = await sentinel_fakes["admin_repo"].list_events()
        healed = [e for e in events if e["id"] == event["id"] and e["status"] == "auto_fixed"]
        assert len(healed) == 1
        assert "flushed" in healed[0]["auto_fix_report"].lower()

    @pytest.mark.asyncio
    async def test_flush_cache_without_owner_is_not_reported_as_healed(
        self, guarded_auto_sentinel_service, sentinel_fakes
    ):
        event = await sentinel_fakes["admin_repo"].insert_event({
            "severity": "warn", "scope": "provider", "agent": "Test",
            "title": "Cache issue", "message": "Stale cache",
            "status": "open", "suggested_fix": "flush_cache", "auto_fix_report": "",
        })
        result = await guarded_auto_sentinel_service.run_cycle()
        assert result["discussion_added"] == 0
        events = await sentinel_fakes["admin_repo"].list_events()
        assert next(e for e in events if e["id"] == event["id"])["status"] == "open"

    @pytest.mark.asyncio
    async def test_discussion_composed(self, sentinel_service, sentinel_fakes):
        sentinel_fakes["ai_keys"].rows[("owner1", "google")] = {
            "owner_id": "owner1", "provider": "google", "status": "quota", "model_count": 3
        }
        result = await sentinel_service.run_cycle()
        assert result["discussion_added"] >= 1
        discussion = await sentinel_fakes["admin_repo"].list_discussion()
        assert len(discussion) >= 1
        agents = {d["agent"] for d in discussion}
        assert "Mr. Arman Ali Khan" in agents
        assert "Mr. Sadath Ali Khan" in agents
        assert "Git-Sir" in agents


class TestSentinelFoundation:
    @pytest.mark.asyncio
    async def test_default_policy_persists_structured_findings_without_healing(self, sentinel_fakes):
        SessionModelCache.clear()
        SessionModelCache.set("owner1:google", [{"id": "cached-model"}])
        sentinel_fakes["ai_keys"].rows[("owner1", "google")] = {
            "owner_id": "owner1", "provider": "google", "status": "quota", "model_count": 3
        }
        service = SentinelService(
            repo=sentinel_fakes["admin_repo"],
            ai_keys=sentinel_fakes["ai_keys"],
            logs=sentinel_fakes["agent_logs"],
            ops=OpsStateService(repo=sentinel_fakes["admin_repo"]),
        )

        result = await service.run_cycle()

        event = (await sentinel_fakes["admin_repo"].list_events())[0]
        assert result["events_added"] == 1
        assert result["degraded"] is False
        assert service.policy.mode == "observe"
        assert event["policy_mode"] == "observe"
        assert event["policy_version"] == 1
        assert event["rule_id"] == "provider.google.quota"
        assert len(event["fingerprint"]) == 64
        assert event["evidence"][0]["attributes"]["provider"] == "google"
        assert event["status"] == "open"
        assert SessionModelCache.get("owner1:google") == [{"id": "cached-model"}]

    def test_policy_rejects_unregistered_automatic_action(self):
        with pytest.raises(ValueError):
            SentinelPolicy(mode="guarded_auto", allowed_actions=frozenset({"delete_user"}))

    @pytest.mark.asyncio
    async def test_stable_fingerprint_deduplicates_open_findings(self, sentinel_service, sentinel_fakes):
        sentinel_fakes["ai_keys"].rows[("owner1", "google")] = {
            "owner_id": "owner1", "provider": "google", "status": "quota", "model_count": 3
        }
        fingerprint = sentinel_service._fingerprint(
            "provider.google.quota",
            scope="provider",
            owner_id="owner1",
            provider="google",
        )
        await sentinel_fakes["admin_repo"].insert_event({
            "severity": "warn",
            "scope": "provider",
            "agent": "Sentinel",
            "title": "Older title for same finding",
            "status": "open",
            "fingerprint": fingerprint,
        })

        result = await sentinel_service.run_cycle()

        assert result["events_added"] == 0
        assert len(await sentinel_fakes["admin_repo"].list_events()) == 1

    @pytest.mark.asyncio
    async def test_disabled_sentinel_toggle_blocks_guarded_auto_action(
        self, guarded_auto_sentinel_service, sentinel_fakes
    ):
        SessionModelCache.clear()
        SessionModelCache.set("owner1:google", [{"id": "cached-model"}])
        event = await sentinel_fakes["admin_repo"].insert_event({
            "severity": "warn",
            "scope": "provider",
            "agent": "Test",
            "title": "Cache issue",
            "message": "Stale cache",
            "status": "open",
            "suggested_fix": "flush_cache",
            "auto_fix_report": "",
            "owner_id": "owner1",
            "provider": "google",
        })
        sentinel_fakes["admin_repo"].state["toggles"]["sentinel"] = False

        await guarded_auto_sentinel_service.run_cycle()

        stored = next(
            item
            for item in await sentinel_fakes["admin_repo"].list_events()
            if item["id"] == event["id"]
        )
        assert stored["status"] == "open"
        assert SessionModelCache.get("owner1:google") == [{"id": "cached-model"}]

    @pytest.mark.asyncio
    async def test_provider_query_failure_returns_degraded_cycle(self, sentinel_fakes):
        class RateLimitedAIKeys(FakeAIKeysRepository):
            async def aggregate_providers(self):
                raise RuntimeError("provider store temporarily rate limited")

        service = SentinelService(
            repo=sentinel_fakes["admin_repo"],
            ai_keys=RateLimitedAIKeys(),
            logs=sentinel_fakes["agent_logs"],
            ops=OpsStateService(repo=sentinel_fakes["admin_repo"]),
        )

        result = await service.run_cycle()

        assert result["degraded"] is True
        assert "warning" in result
        events = await sentinel_fakes["admin_repo"].list_events()
        assert events[0]["rule_id"] == "provider.scan.unavailable"


class TestProviderSuggestions:
    def test_suggestions_exist(self):
        assert PROVIDER_SUGGESTIONS["active"] == "Healthy — no action needed."
        assert "Replace" in PROVIDER_SUGGESTIONS["quota"]
        assert "Replace" in PROVIDER_SUGGESTIONS["error"]
        assert "Not configured" in PROVIDER_SUGGESTIONS["untested"]