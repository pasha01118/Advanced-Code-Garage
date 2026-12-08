import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.event_bus import EventBus
from app.repositories.admin_repo import AdminRepository
from app.repositories.agent_logs import AgentLogsRepository
from app.repositories.ai_keys import AIKeysRepository
from app.services.ai_catalog import list_catalog
from app.services.ai_integration import SessionModelCache
from app.services.notifications import NotificationService
from app.services.ops_state import OpsStateService

logger = logging.getLogger(__name__)
sentinel_bus = EventBus()

SAFE_AUTOMATIC_ACTIONS = frozenset({"flush_cache"})

PROVIDER_SUGGESTIONS = {
    "active": "Healthy — no action needed.",
    "quota": "Replace — quota exhausted. Switch provider or plan.",
    "error": "Replace — key rejected by the provider.",
    "untested": "Not configured — add a key to enable.",
}


class SentinelPolicy(BaseModel):
    """Small, immutable policy boundary for Sentinel actions.

    The default is observe-only. A write is possible only in guarded-auto mode
    and only for an explicitly allow-listed, reversible action.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int = Field(default=1, ge=1)
    mode: Literal["observe", "recommend", "guarded_auto", "manual"] = "observe"
    allowed_actions: frozenset[str] = Field(default_factory=frozenset)

    @field_validator("allowed_actions")
    @classmethod
    def only_known_safe_actions(cls, actions: frozenset[str]) -> frozenset[str]:
        unknown = actions - SAFE_AUTOMATIC_ACTIONS
        if unknown:
            raise ValueError(f"Unknown automatic action(s): {', '.join(sorted(unknown))}")
        return actions

    def permits(self, action: str) -> bool:
        return self.mode == "guarded_auto" and action in self.allowed_actions


class SentinelEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, max_length=80)
    summary: str = Field(min_length=1, max_length=500)
    observed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    attributes: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class SentinelFinding(BaseModel):
    """Validated, versioned record persisted for every Sentinel finding."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str = Field(min_length=1, max_length=120)
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    severity: Literal["info", "warn", "error"]
    scope: str = Field(min_length=1, max_length=80)
    agent: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=240)
    message: str = Field(default="", max_length=2000)
    status: Literal["open", "resolved", "auto_fixed"] = "open"
    suggested_fix: str = Field(default="", max_length=1000)
    auto_fix_report: str = Field(default="", max_length=2000)
    owner_id: str | None = None
    provider: str | None = None
    confidence: float = Field(default=1.0, ge=0, le=1)
    policy_version: int = Field(default=1, ge=1)
    policy_mode: Literal["observe", "recommend", "guarded_auto", "manual"] = "observe"
    evidence: list[SentinelEvidence] = Field(default_factory=list)


class SentinelService:
    """Provider/error monitor with policy-bounded, observable remediation."""

    def __init__(
        self,
        repo: AdminRepository | None = None,
        ops: OpsStateService | None = None,
        ai_keys: AIKeysRepository | None = None,
        logs: AgentLogsRepository | None = None,
        bus: EventBus | None = None,
        notifications: NotificationService | None = None,
        policy: SentinelPolicy | None = None,
    ) -> None:
        self.repo = repo or AdminRepository()
        self.ops = ops or OpsStateService()
        self.ai_keys = ai_keys or AIKeysRepository()
        self.logs = logs or AgentLogsRepository()
        self.notifications = notifications
        self.bus = bus or sentinel_bus
        self.policy = policy or SentinelPolicy()
        self.running = False
        self.last_run_at: datetime | None = None
        self._cycle_degraded = False

    @staticmethod
    def _fingerprint(
        rule_id: str,
        *,
        scope: str,
        owner_id: str | None = None,
        provider: str | None = None,
    ) -> str:
        identity = json.dumps(
            {"rule_id": rule_id, "scope": scope, "owner_id": owner_id, "provider": provider},
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()

    def _finding(
        self,
        *,
        rule_id: str,
        severity: Literal["info", "warn", "error"],
        scope: str,
        agent: str,
        title: str,
        message: str,
        confidence: float,
        evidence: list[SentinelEvidence],
        suggested_fix: str = "",
        owner_id: str | None = None,
        provider: str | None = None,
    ) -> SentinelFinding:
        return SentinelFinding(
            rule_id=rule_id,
            fingerprint=self._fingerprint(
                rule_id, scope=scope, owner_id=owner_id, provider=provider
            ),
            severity=severity,
            scope=scope,
            agent=agent,
            title=title,
            message=message,
            suggested_fix=suggested_fix,
            owner_id=owner_id,
            provider=provider,
            confidence=confidence,
            policy_version=self.policy.version,
            policy_mode=self.policy.mode,
            evidence=evidence,
        )

    async def _open_finding_identities(self) -> tuple[set[str], set[str]]:
        try:
            events = await self.repo.list_events(limit=200) or []
        except Exception as exc:
            self._cycle_degraded = True
            logger.warning("Sentinel could not load open findings (%s)", type(exc).__name__)
            return set(), set()
        open_events = [
            event
            for event in events
            if isinstance(event, dict) and event.get("status") == "open"
        ]
        return (
            {str(event["title"]) for event in open_events if event.get("title")},
            {str(event["fingerprint"]) for event in open_events if event.get("fingerprint")},
        )

    async def run_cycle(self) -> dict:
        if self.running:
            return {
                "events_added": 0,
                "discussion_added": 0,
                "skipped": True,
                "degraded": False,
            }
        self.running = True
        self.last_run_at = datetime.now(timezone.utc)
        self._cycle_degraded = False
        for repository in (self.repo, getattr(self.ops, "repo", None)):
            reset_degraded = getattr(repository, "reset_degraded", None)
            if callable(reset_degraded):
                reset_degraded()
        try:
            try:
                state = await self.ops.get_state() or {}
            except Exception as exc:
                state = {"status": "unknown"}
                self._cycle_degraded = True
                logger.warning("Sentinel could not load operational state (%s)", type(exc).__name__)

            findings: list[SentinelFinding] = []
            for scan in (self._scan_providers, self._scan_logs):
                try:
                    findings.extend(await scan())
                except Exception as exc:
                    self._cycle_degraded = True
                    logger.warning("Sentinel scan failed (%s)", type(exc).__name__)

            added = 0
            open_titles, open_fingerprints = await self._open_finding_identities()
            for finding in findings:
                if finding.title in open_titles or finding.fingerprint in open_fingerprints:
                    continue
                payload = finding.model_dump(mode="json", exclude_none=True)
                try:
                    persisted = await self.repo.insert_event(payload)
                except Exception as exc:
                    self._cycle_degraded = True
                    logger.warning("Sentinel finding persistence failed (%s)", type(exc).__name__)
                    continue
                if not persisted:
                    self._cycle_degraded = True
                    continue
                if "rule_id" not in persisted:
                    # Older installations can persist the legacy columns while
                    # migration 0009 is pending; keep the scan available but flag
                    # that structured fields are not durable yet.
                    self._cycle_degraded = True
                added += 1
                open_titles.add(finding.title)
                open_fingerprints.add(finding.fingerprint)
                event = {**payload, **persisted}
                await self._publish({"type": "event", "data": event})
                if self.notifications:
                    try:
                        await self.notifications.from_sentinel_event(
                            finding.owner_id, event
                        )
                    except Exception as exc:
                        self._cycle_degraded = True
                        logger.warning("Sentinel notification failed (%s)", type(exc).__name__)

            healed = await self._heal(state)
            discussion_added = 0
            discussion = self._compose_discussion(findings, healed, state) if findings or healed else []
            for agent, message in discussion:
                try:
                    row = await self.repo.append_discussion(agent=agent, message=message)
                except Exception as exc:
                    self._cycle_degraded = True
                    logger.warning("Sentinel discussion persistence failed (%s)", type(exc).__name__)
                    continue
                if row:
                    discussion_added += 1
                    await self._publish({"type": "discussion", "data": row})
                else:
                    self._cycle_degraded = True
            self._cycle_degraded = self._cycle_degraded or any(
                bool(getattr(repository, "is_degraded", False))
                for repository in (self.repo, getattr(self.ops, "repo", None))
                if repository is not None
            )
            result = {
                "events_added": added,
                "discussion_added": discussion_added,
                "skipped": False,
                "degraded": self._cycle_degraded,
            }
            if self._cycle_degraded:
                result["warning"] = "Sentinel completed with partial storage or scan availability."
            return result
        finally:
            self.running = False

    async def _publish(self, event: dict[str, Any]) -> None:
        try:
            await self.bus.publish(event)
        except Exception as exc:
            self._cycle_degraded = True
            logger.warning("Sentinel event publish failed (%s)", type(exc).__name__)

    async def _scan_providers(self) -> list[SentinelFinding]:
        catalog_ids = {provider["id"] for provider in list_catalog() if provider.get("id")}
        try:
            aggregate_rows = await self.ai_keys.aggregate_providers() or []
        except Exception as exc:
            self._cycle_degraded = True
            logger.warning("Sentinel provider scan unavailable (%s)", type(exc).__name__)
            return [
                self._finding(
                    rule_id="provider.scan.unavailable",
                    severity="warn",
                    scope="system",
                    agent="Sentinel-Scan",
                    title="Provider health scan unavailable",
                    message="Provider health data could not be read; no provider status was inferred.",
                    confidence=1.0,
                    evidence=[SentinelEvidence(
                        source="provider_health_scan",
                        summary="Provider health query was unavailable.",
                    )],
                )
            ]

        aggregates = {
            str(row["provider"]): row
            for row in aggregate_rows
            if isinstance(row, dict) and row.get("provider")
        }
        failing_by_provider: dict[str, list[dict]] = {}
        try:
            failing_rows = await self.ai_keys.list_failing() or []
            for row in failing_rows:
                if not isinstance(row, dict) or not row.get("provider"):
                    continue
                failing_by_provider.setdefault(str(row["provider"]), []).append(row)
        except Exception as exc:
            # Aggregate status is still useful; without owner data no scoped
            # cache action can be proposed or run.
            self._cycle_degraded = True
            logger.warning("Sentinel failing-key detail unavailable (%s)", type(exc).__name__)

        findings: list[SentinelFinding] = []
        for provider in sorted(catalog_ids):
            aggregate = aggregates.get(provider) or {}
            configured = int(aggregate.get("configured") or 0)
            active = int(aggregate.get("active") or 0)
            quota = int(aggregate.get("quota") or 0)
            error_count = int(aggregate.get("error") or 0)
            models = int(aggregate.get("models") or 0)
            if configured == 0:
                status_label, message = "untested", "Not configured by any user."
            elif active > 0:
                status_label, message = "active", "Healthy."
            elif quota > 0:
                status_label, message = "quota", "Quota exhausted for connected keys."
            else:
                status_label, message = "error", "Connected keys are failing."

            try:
                saved = await self.repo.upsert_provider_metrics(
                    provider=provider,
                    status=status_label,
                    message=message,
                    model_count=models,
                    tokens_used=0,
                    balance_available=None,
                )
                if saved is False:
                    self._cycle_degraded = True
            except Exception as exc:
                self._cycle_degraded = True
                logger.warning("Sentinel provider metric persistence failed (%s)", type(exc).__name__)

            if status_label not in ("error", "quota"):
                continue

            severity: Literal["warn", "error"] = "error" if status_label == "error" else "warn"
            failing = failing_by_provider.get(provider) or []
            scoped_rows = failing or [None]
            for row in scoped_rows:
                owner = str(row["owner_id"]) if row and row.get("owner_id") else None
                rule_id = f"provider.{provider}.{status_label}"
                findings.append(
                    self._finding(
                        rule_id=rule_id,
                        severity=severity,
                        scope="provider",
                        agent="Sentinel-Scan",
                        title=(
                            f"Provider {provider} needs attention ({owner})"
                            if owner
                            else f"Provider {provider} needs attention"
                        ),
                        message=f"{provider}: {message}",
                        confidence=0.95,
                        suggested_fix=(
                            f"flush_cache: {PROVIDER_SUGGESTIONS[status_label]}"
                            if owner
                            else PROVIDER_SUGGESTIONS[status_label]
                        ),
                        owner_id=owner,
                        provider=provider,
                        evidence=[SentinelEvidence(
                            source="provider_key_status",
                            summary=f"Provider status is {status_label}.",
                            attributes={
                                "provider": provider,
                                "status": status_label,
                                "configured": configured,
                                "active": active,
                                "quota": quota,
                                "errors": error_count,
                                "models": models,
                            },
                        )],
                    )
                )
        return findings

    async def _scan_logs(self) -> list[SentinelFinding]:
        try:
            recent = await self.logs.recent(limit=100) or []
        except Exception as exc:
            self._cycle_degraded = True
            logger.warning("Sentinel log scan unavailable (%s)", type(exc).__name__)
            return [
                self._finding(
                    rule_id="agent_logs.scan.unavailable",
                    severity="warn",
                    scope="system",
                    agent="Sadath-Audit",
                    title="Agent log scan unavailable",
                    message="Recent agent logs could not be read; no log health was inferred.",
                    confidence=1.0,
                    evidence=[SentinelEvidence(
                        source="agent_log_scan",
                        summary="Agent log query was unavailable.",
                    )],
                )
            ]

        errors = [
            entry for entry in recent
            if isinstance(entry, dict) and str(entry.get("level") or "").lower() == "error"
        ]
        if not errors:
            return []
        return [
            self._finding(
                rule_id="agent_logs.recent_errors",
                severity="warn",
                scope="system",
                agent="Sadath-Audit",
                title=f"{len(errors)} error(s) in recent agent logs",
                message=f"{len(errors)} recent agent-log error(s) need review.",
                confidence=0.9,
                suggested_fix="review_logs",
                evidence=[SentinelEvidence(
                    source="agent_logs",
                    summary=f"{len(errors)} error entries were found in the recent log window.",
                    attributes={"error_count": len(errors)},
                )],
            )
        ]

    async def _heal(self, state: dict) -> list[dict]:
        """Apply allow-listed actions only while Sentinel is explicitly enabled."""
        if not isinstance(state, dict):
            return []
        toggles = state.get("toggles")
        if (
            state.get("status") != "running"
            or not isinstance(toggles, dict)
            or toggles.get("sentinel") is not True
            or not self.policy.permits("flush_cache")
        ):
            return []
        try:
            events = await self.repo.list_events(limit=200) or []
        except Exception as exc:
            self._cycle_degraded = True
            logger.warning("Sentinel remediation queue unavailable (%s)", type(exc).__name__)
            return []

        healed: list[dict] = []
        for event in events:
            if not isinstance(event, dict) or event.get("status") != "open":
                continue
            fix = str(event.get("suggested_fix") or "")
            action = fix.split(":", 1)[0].strip()
            if action != "flush_cache" or not self.policy.permits(action):
                continue
            owner = event.get("owner_id")
            provider = event.get("provider")
            if not owner:
                # A global flush would affect unrelated users; leave it open.
                continue
            if provider:
                SessionModelCache.pop(f"{owner}:{provider}")
                report = f"Sentinel flushed the stale model cache for {owner}/{provider}."
            else:
                for catalog_entry in list_catalog():
                    SessionModelCache.pop(f"{owner}:{catalog_entry['id']}")
                report = f"Sentinel flushed the stale model cache for {owner}."
            try:
                updated = await self.repo.mark_event(event["id"], status="auto_fixed", report=report)
            except Exception as exc:
                self._cycle_degraded = True
                logger.warning("Sentinel remediation record failed (%s)", type(exc).__name__)
                continue
            if updated is False:
                self._cycle_degraded = True
                continue
            item = {"id": event.get("id"), "title": event.get("title"), "report": report}
            healed.append(item)
            await self._publish({"type": "heal", "data": item})
        return healed

    def _compose_discussion(
        self,
        findings: list[SentinelFinding],
        healed: list[dict],
        state: dict,
    ) -> list[tuple[str, str]]:
        issue_count = len(findings)
        healed_count = len(healed)
        status_label = state.get("status", "unknown")
        messages: list[tuple[str, str]] = [
            (
                "Mr. Arman Ali Khan",
                f"Cycle complete: surveyed {len(list_catalog())} providers and recent agent logs. "
                f"{issue_count} issue(s) surfaced for analysis.",
            )
        ]
        if issue_count:
            messages.append(
                (
                    "Mr. Sadath Ali Khan",
                    f"Security gate review: {issue_count} finding(s) open. "
                    + " ".join(f"- {finding.agent}: {finding.title}" for finding in findings[:4])
                    + " Recommendations recorded; Sentinel policy is observe-only by default.",
                )
            )
        if healed_count:
            messages.append(
                (
                    "Git-Sir",
                    f"Policy-approved self-healing executed {healed_count} safe fix(es): "
                    + "; ".join(str(item.get("title") or "finding") for item in healed)
                    + ". Reports appended.",
                )
            )
        messages.append(
            (
                "Git-Sir",
                f"Operational state is '{status_label}'. Sentinel is standing by for the next cycle.",
            )
        )
        return messages[:4]
