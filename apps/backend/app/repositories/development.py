from app.repositories.base import SupabaseRepository

SESSIONS = "dev_sessions"
MESSAGES = "dev_messages"


class DevelopmentRepository(SupabaseRepository):
    """Owner-scoped development sessions and their discussion messages."""

    async def create_session(self, owner_id: str, row: dict) -> dict:
        payload = {**row, "owner_id": owner_id}
        res = await self._run(self.db.table(SESSIONS).insert(payload).execute)
        return self._row(res) or payload

    async def get_session(self, session_id: str, owner_id: str | None = None) -> dict | None:
        query = self.db.table(SESSIONS).select("*").eq("id", session_id)
        if owner_id:
            query = query.eq("owner_id", owner_id)
        res = await self._run(query.limit(1).execute)
        return self._row(res)

    async def list_sessions(self, owner_id: str, limit: int = 100) -> list[dict]:
        res = await self._run(
            self.db.table(SESSIONS)
            .select("*")
            .eq("owner_id", owner_id)
            .order("updated_at", desc=True)
            .limit(limit)
            .execute
        )
        return res.data or []

    async def update_session(
        self, session_id: str, owner_id: str, fields: dict
    ) -> dict | None:
        res = await self._run(
            self.db.table(SESSIONS)
            .update(fields)
            .eq("id", session_id)
            .eq("owner_id", owner_id)
            .execute
        )
        return self._row(res)

    async def add_message(
        self, session_id: str, author: str, role: str, kind: str, message: str
    ) -> dict:
        row = {
            "session_id": session_id,
            "author": author,
            "role": role,
            "kind": kind,
            "message": message,
        }
        res = await self._run(self.db.table(MESSAGES).insert(row).execute)
        return self._row(res) or row

    async def list_messages(
        self, session_id: str, limit: int = 200
    ) -> list[dict]:
        res = await self._run(
            self.db.table(MESSAGES)
            .select("*")
            .eq("session_id", session_id)
            .order("created_at")
            .limit(limit)
            .execute
        )
        return res.data or []
