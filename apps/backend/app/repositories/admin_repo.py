import logging
from datetime import datetime, timezone

from app.core.storage_diagnostics import storage_failure_reason
from app.repositories.base import SupabaseRepository

logger = logging.getLogger(__name__)

STATE_TABLENAME = "app_state"
METRICS_TABLENAME = "provider_metrics"
EVENTS_TABLENAME = "sentinel_events"
DISCUSSION_TABLENAME = "sentinel_discussion"

DEFAULT_TOGGLES: dict[str, bool] = {
    "swarm": True,
    "git_ops": True,
    "deployments": True,
    "ai_routing": True,
    "sentinel": True,
    "signups": True,
    "telemetry": True,
}

_LEGACY_EVENT_FIELDS = {
    "severity",
    "scope",
    "agent",
    "title",
    "message",
    "status",
    "suggested_fix",
    "auto_fix_report",
    "owner_id",
    "provider",
}


def _error_code(exc: Exception) -> str | None:
    code = getattr(exc, "code", None)
    if code:
        return str(code).upper()
    payload = getattr(exc, "_raw_error", None)
    if isinstance(payload, dict) and payload.get("code"):
        return str(payload["code"]).upper()
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], dict) and args[0].get("code"):
        return str(args[0]["code"]).upper()
    return None


def _is_missing_table(exc: Exception) -> bool:
    code = _error_code(exc)
    message = str(exc).lower()
    return code in {"42P01", "PGRST205"} or "could not find the table" in message or "relation does not exist" in message


def _is_missing_column(exc: Exception) -> bool:
    code = _error_code(exc)
    message = str(exc).lower()
    return code in {"42703", "PGRST204"} or "could not find the column" in message or "column does not exist" in message


class AdminRepository(SupabaseRepository):
    """Operational state, provider metrics, and Sentinel persistence.

    Optional admin/Sentinel tables can lag behind an API deployment. Read paths
    return safe, typed defaults for missing relations/columns; they do not turn
    a PostgREST schema-cache error into an unhandled HTTP 500.
    """

    def __init__(self, db=None) -> None:
        super().__init__(db=db)
        self._degraded_operations: set[str] = set()

    @property
    def is_degraded(self) -> bool:
        return bool(self._degraded_operations)

    def reset_degraded(self) -> None:
        self._degraded_operations.clear()

    def _log_degraded(self, operation: str, exc: Exception) -> None:
        self._degraded_operations.add(operation)
        logger.warning(
            "Admin repository %s degraded (root_cause=%s)",
            operation,
            storage_failure_reason(exc),
        )

    # -- app state -----------------------------------------------------------

    @staticmethod
    def _unavailable_state() -> dict:
        # Missing control-plane storage must fail closed for gated writes.
        return {
            "id": 1,
            "status": "maintenance",
            "message": "Operational state storage is unavailable; service is in fail-closed mode.",
            "toggles": {name: False for name in DEFAULT_TOGGLES},
            "updated_at": None,
            "degraded": True,
            "warning": "Operational state storage is unavailable; service is in fail-closed mode.",
        }

    async def get_state(self) -> dict:
        try:
            res = await self._run(
                self.db.table(STATE_TABLENAME).select("*").eq("id", 1).limit(1).execute
            )
        except Exception as exc:
            self._log_degraded("get_state", exc)
            return self._unavailable_state()

        row = self._row(res)
        if row is None:
            return {
                "id": 1,
                "status": "running",
                "message": "",
                "toggles": dict(DEFAULT_TOGGLES),
                # Signals "no persisted row yet" to conditional writers.
                "updated_at": None,
            }
        toggles = {**DEFAULT_TOGGLES, **(row.get("toggles") or {})}
        row["toggles"] = toggles
        row.pop("id", None)
        return row

    async def set_state(self, *, status: str, message: str = "") -> dict:
        payload = {
            "status": status,
            "message": message,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        # Upsert: an environment without the seeded row must not silently
        # discard an admin's state change.
        await self._run(
            self.db.table(STATE_TABLENAME)
            .upsert({"id": 1, **payload}, on_conflict="id")
            .execute
        )
        return await self.get_state()

    async def set_toggle(self, name: str, enabled: bool) -> dict:
        # Optimistic concurrency control: without the updated_at predicate two
        # admins toggling at once silently overwrite each other's change.
        for _ in range(3):
            current = await self.get_state()
            toggles = dict(current["toggles"])
            toggles[name] = enabled
            payload = {
                "toggles": toggles,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            previous = current.get("updated_at")
            if not previous:
                # No persisted row: seed it now rather than no-oping forever.
                await self._run(
                    self.db.table(STATE_TABLENAME)
                    .upsert({"id": 1, **payload}, on_conflict="id")
                    .execute
                )
                return await self.get_state()
            query = (
                self.db.table(STATE_TABLENAME)
                .update(payload)
                .eq("id", 1)
                .eq("updated_at", previous)
            )
            res = await self._run(query.execute)
            row = self._row(res)
            if row is not None:
                return self._normalise(row)
        raise RuntimeError("Concurrent admin-toggle update; please retry")

    @staticmethod
    def _normalise(row: dict) -> dict:
        toggles = {**DEFAULT_TOGGLES, **(row.get("toggles") or {})}
        row = dict(row)
        row["toggles"] = toggles
        row.pop("id", None)
        return row

    # -- provider metrics ----------------------------------------------------

    async def upsert_provider_metrics(
        self,
        *,
        provider: str,
        status: str,
        message: str = "",
        model_count: int = 0,
        tokens_used: int = 0,
        balance_available: float | None = None,
    ) -> bool:
        payload = {
            "provider": provider,
            "status": status,
            "message": message,
            "model_count": model_count,
            "tokens_used": tokens_used,
            "balance_available": balance_available,
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            await self._run(
                self.db.table(METRICS_TABLENAME).upsert(payload, on_conflict="provider").execute
            )
        except Exception as exc:
            self._log_degraded("upsert_provider_metrics", exc)
            return False
        return True

    async def list_provider_metrics(self) -> list[dict]:
        try:
            res = await self._run(
                self.db.table(METRICS_TABLENAME).select("*").order("provider").execute
            )
        except Exception as exc:
            self._log_degraded("list_provider_metrics", exc)
            return []
        data = getattr(res, "data", None) or []
        return [row for row in data if isinstance(row, dict)]

    # -- sentinel events -----------------------------------------------------

    async def insert_event(self, event: dict) -> dict | None:
        payload = dict(event)
        try:
            res = await self._run(self.db.table(EVENTS_TABLENAME).insert(payload).execute)
        except Exception as exc:
            if _is_missing_table(exc):
                self._log_degraded("insert_event", exc)
                return None
            if not _is_missing_column(exc):
                self._log_degraded("insert_event", exc)
                return None

            # An older schema may have the original event columns but not the
            # structured metadata from migration 0009. Persist the core finding
            # when possible; the API response still carries the validated data.
            legacy_payload = {
                key: value for key, value in payload.items() if key in _LEGACY_EVENT_FIELDS
            }
            try:
                res = await self._run(
                    self.db.table(EVENTS_TABLENAME).insert(legacy_payload).execute
                )
            except Exception as retry_exc:
                self._log_degraded("insert_event_legacy", retry_exc)
                return None
        return self._row(res)

    async def list_events(self, limit: int = 100) -> list[dict]:
        try:
            res = await self._run(
                self.db.table(EVENTS_TABLENAME)
                .select("*")
                .order("created_at", desc=True)
                .limit(limit)
                .execute
            )
        except Exception as exc:
            self._log_degraded("list_events", exc)
            return []
        data = getattr(res, "data", None) or []
        return [row for row in data if isinstance(row, dict)]

    async def mark_event(self, event_id: str, *, status: str, report: str = "") -> bool:
        try:
            await self._run(
                self.db.table(EVENTS_TABLENAME)
                .update(
                    {
                        "status": status,
                        "auto_fix_report": report,
                        "resolved_at": datetime.now(timezone.utc).isoformat(),
                    }
                )
                .eq("id", event_id)
                .execute
            )
        except Exception as exc:
            self._log_degraded("mark_event", exc)
            return False
        return True

    # -- sentinel discussion -------------------------------------------------

    async def append_discussion(self, *, agent: str, message: str) -> dict | None:
        try:
            res = await self._run(
                self.db.table(DISCUSSION_TABLENAME)
                .insert({"agent": agent, "message": message})
                .execute
            )
        except Exception as exc:
            self._log_degraded("append_discussion", exc)
            return None
        return self._row(res)

    async def list_discussion(self, limit: int = 100) -> list[dict]:
        try:
            res = await self._run(
                self.db.table(DISCUSSION_TABLENAME)
                .select("*")
                .order("id", desc=True)
                .limit(limit)
                .execute
            )
        except Exception as exc:
            self._log_degraded("list_discussion", exc)
            return []
        data = getattr(res, "data", None) or []
        return list(reversed([row for row in data if isinstance(row, dict)]))
