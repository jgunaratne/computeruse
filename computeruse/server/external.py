"""Sessions driven by an agent outside this server, one action at a time (over MCP, see mcp.py)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from computeruse.agent.external import Content, ExternalModelClient
from computeruse.telemetry.events import SessionStatus

if TYPE_CHECKING:
    from computeruse.server.orchestrator import Orchestrator
    from computeruse.server.runner import SessionRunner

# An answer must come before proxies and MCP clients give up on the request. The agent then asks again.
ANSWER_WITHIN_S = 25.0
LIMITS = {"max_steps": 500, "max_duration_s": 4 * 3600.0}

STILL_BUSY = {
    SessionStatus.AWAITING_APPROVAL: "Not done yet: a person has to approve this action first. Call computer_wait.",
    SessionStatus.PAUSED: "Not done yet: a person paused the session or is using the computer. Call computer_wait.",
}


class ExternalAgents:
    def __init__(self, orch: Orchestrator) -> None:
        self.orch = orch

    async def computers(self) -> list[dict[str, Any]]:
        await self.orch.registry.refresh()
        return [{"id": b.id, "name": b.label, "about": b.description} for b in self.orch.registry.list() if b.available]

    async def open(self, computer: str, task: str) -> tuple[str, Content]:
        record = await self.orch.create_session(task=task, backend=computer, model=ExternalModelClient.name,
                                                overrides=dict(LIMITS), tags=["outside agent"])
        return record.id, await self.wait(record.id)

    async def act(self, session_id: str, action: dict[str, Any], say: str | None = None) -> Content:
        runner = self._runner(session_id)
        if not runner.done.is_set():
            runner.model.act(action, say)
        return await self.wait(session_id)

    async def wait(self, session_id: str) -> Content:
        """The outcome of the last action, or a note on what it is waiting for."""
        runner = self._runner(session_id)
        if runner.model.ready and runner.model.results.empty():
            return [_note("Nothing is running. Send the next action with computer_act.")]
        result = asyncio.ensure_future(runner.model.results.get())
        ended = asyncio.ensure_future(runner.done.wait())
        await asyncio.wait({result, ended}, timeout=ANSWER_WITHIN_S, return_when=asyncio.FIRST_COMPLETED)
        finished = {task for task in (result, ended) if task.done()}
        for task in (result, ended):
            task.cancel()
        if result in finished:
            return result.result()
        if ended in finished:
            r = runner.record
            return [_note(f"The session is over ({r.outcome.value if r.outcome else r.status.value}): "
                          f"{r.outcome_reason or 'no reason given'}. Open a new one to go on.")]
        return [_note(STILL_BUSY.get(runner.record.status, "Not done yet. Call computer_wait."))]

    async def close(self, session_id: str, summary: str) -> None:
        runner = self._runner(session_id)
        if runner.done.is_set():
            return
        if runner.model.ready:
            runner.model.finish(summary)
        else:
            await runner.control("cancel", {})
        await self.orch.wait(session_id, timeout=ANSWER_WITHIN_S)

    def _runner(self, session_id: str) -> SessionRunner:
        runner = self.orch.runners.get(session_id)
        if runner is None or not isinstance(runner.model, ExternalModelClient):
            raise ValueError(f"no open session {session_id!r}; open one with computer_open")
        return runner


def _note(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}
