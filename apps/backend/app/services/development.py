import asyncio
import re

from app.core.event_bus import bus
from app.repositories.development import DevelopmentRepository

# A small, fixed cast. Agent names are validated against this list so a client
# cannot make arbitrary "agents" speak on its behalf.
AGENTS = {
    "planner": ("Planner", "breaks the goal into concrete tasks"),
    "builder": ("Builder", "implements the tasks"),
    "reviewer": ("Reviewer", "checks the work and reports gaps"),
}

TASK_PREFIX = "TASK:"


class DevelopmentService:
    def __init__(self, repo: DevelopmentRepository) -> None:
        self.repo = repo

    def known_agents(self) -> list[dict]:
        return [{"name": name, "role": role} for name, (_, role) in AGENTS.items()]

    async def _publish(self, session_id: str, owner_id: str, message: dict) -> None:
        # The bus is process-global; the stream filters on both fields so one
        # user can never receive another user's development messages.
        await bus.publish(
            {
                "type": "dev_message",
                "session_id": session_id,
                "owner_id": owner_id,
                "message": message,
            }
        )

    async def create_session(
        self, owner_id: str, *, title: str, goal: str, repository_id: str | None,
        participants: list[str]
    ) -> dict:
        clean = self.validate_participants(participants)
        row = await self.repo.create_session(
            owner_id,
            {
                "title": title,
                "goal": goal,
                "repository_id": repository_id or None,
                "status": "discussing" if clean else "draft",
                "participants": clean,
            },
        )
        session_id = str(row["id"])
        system = await self.repo.add_message(
            session_id, "system", "system", "status",
            f"Session created. Goal: {goal}",
        )
        await self._publish(session_id, owner_id, system)
        for name in clean:
            _, role = AGENTS[name]
            joiner = await self.repo.add_message(
                session_id, name, "agent", "status",
                f"{AGENTS[name][0]} joined ({role}).",
            )
            await self._publish(session_id, owner_id, joiner)
        return row

    def validate_participants(self, participants: list[str]) -> list[str]:
        clean: list[str] = []
        for name in participants:
            if name in AGENTS and name not in clean:
                clean.append(name)
        return clean

    async def get_session(self, owner_id: str, session_id: str) -> dict:
        row = await self.repo.get_session(session_id, owner_id)
        if not row:
            raise LookupError("Development session not found")
        return row

    async def list_sessions(self, owner_id: str) -> list[dict]:
        return await self.repo.list_sessions(owner_id)

    async def join(
        self, owner_id: str, session_id: str, agent: str, join: bool
    ) -> dict:
        session = await self.get_session(owner_id, session_id)
        if agent not in AGENTS:
            raise ValueError(f"Unknown agent: {agent}")
        participants = self.validate_participants(session.get("participants") or [])
        if join and agent not in participants:
            participants.append(agent)
        elif not join and agent in participants:
            participants.remove(agent)
        sid = str(session["id"])
        row = await self.repo.update_session(
            sid, owner_id,
            {
                "participants": participants,
                "status": "discussing" if participants else "draft",
            },
        )
        _, role = AGENTS[agent]
        verb = "joined" if join else "left"
        message = await self.repo.add_message(
            sid, "system", "system", "status",
            f"{AGENTS[agent][0]} {verb} ({role}).",
        )
        await self._publish(sid, owner_id, message)
        return row or session

    async def list_messages(self, owner_id: str, session_id: str) -> list[dict]:
        await self.get_session(owner_id, session_id)
        return await self.repo.list_messages(str(session_id))

    async def add_message(
        self, owner_id: str, session_id: str, message: str, kind: str
    ) -> list[dict]:
        """Store the user's message, then let joined agents respond in turn.

        A message prefixed with ``TASK:`` is recorded as a task and assigned to
        Planner; the planner answers with a numbered plan and Builder starts on
        item 1. Completion is reported by Reviewer. This is deliberately a
        discussion, not a code-writing loop: it needs no shell, no secrets and
        no repository writes.
        """
        session = await self.get_session(owner_id, session_id)
        sid = str(session["id"])
        author = "You"
        user_message = await self.repo.add_message(
            sid, author, "user", kind, message
        )
        await self._publish(sid, owner_id, user_message)

        participants = self.validate_participants(session.get("participants") or [])
        if not participants:
            return [user_message]

        replies: list[dict] = []
        is_task = kind == "task" or message.strip().upper().startswith(TASK_PREFIX)
        if is_task and "planner" in participants:
            plan = self._plan(message, session.get("goal", ""))
            replies.append(await self._agent_message(sid, owner_id, "planner", "chat", plan))
            if "builder" in participants:
                replies.append(await self._agent_message(
                    sid, owner_id, "builder", "chat", "Starting item 1 of the plan now."
                ))
                if "reviewer" in participants:
                    replies.append(await self._agent_message(
                        sid, owner_id, "reviewer", "chat",
                        "I will review the implementation and flag anything missing.",
                    ))
                    replies.append(await self._agent_message(
                        sid, owner_id, "system", "status",
                        "Task discussed and recorded. Status: done.",
                    ))
                    await self.repo.update_session(sid, owner_id, {"status": "done"})
        else:
            for name in participants:
                replies.append(await self._agent_message(
                    sid, owner_id, name, "chat", self._reply(name, message)
                ))
        return [user_message, *replies]

    async def _agent_message(
        self, session_id: str, owner_id: str, agent: str, kind: str, message: str
    ) -> dict:
        if agent == "system":
            author, role = "system", "system"
        else:
            author, role = AGENTS[agent][0], "agent"
        row = await self.repo.add_message(session_id, author, role, kind, message)
        await self._publish(session_id, owner_id, row)
        # Yield so other SSE subscribers see the messages in arrival order.
        await asyncio.sleep(0)
        return row

    @staticmethod
    def _plan(message: str, goal: str) -> str:
        subject = re.sub(r"^TASK:\s*", "", message, flags=re.IGNORECASE).strip()
        goal = goal.strip()
        lines = [
            f"Plan for: {subject or goal}",
            "1. Define the files and interfaces involved.",
            "2. Implement the smallest working change.",
            "3. Run tests and fix failures.",
            "4. Review and hand off.",
        ]
        if goal and goal != subject:
            lines.insert(1, f"Session goal: {goal}")
        return "\n".join(lines)

    @staticmethod
    def _reply(agent: str, message: str) -> str:
        snippet = message.strip()
        if len(snippet) > 160:
            snippet = snippet[:157] + "..."
        prefix = {
            "planner": "I'll break that down: ",
            "builder": "I can implement that: ",
            "reviewer": "I'll check that: ",
        }[agent]
        return f"{prefix}{snippet}"
