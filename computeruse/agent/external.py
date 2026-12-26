"""An agent outside this server as the model of a session.

It decides, everything else stays the same: the loop asks for a turn, and instead of calling a model API this
client hands over the latest screen and waits for the agent to send its next action (see server/external.py).
Guardrails, approvals, budgets, the recording and the live view therefore apply as in any other session.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

from computeruse.agent.loop import SessionCancelled
from computeruse.agent.model import ModelError, ModelTurn

Content = list[dict[str, Any]]


class ExternalModelClient:
    name = "external"

    def __init__(self, idle_s: float = 600.0) -> None:
        self.idle_s = idle_s
        self.results: asyncio.Queue[Content] = asyncio.Queue()  # what the agent has not seen yet
        self.ready = False  # the loop is waiting for the agent's next turn
        self._turns: asyncio.Queue[ModelTurn | None] = asyncio.Queue()

    # -- the loop's side -----------------------------------------------------

    async def create(self, *, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                     max_tokens: int) -> ModelTurn:
        started = time.perf_counter()
        self.results.put_nowait(messages[-1]["content"])
        self.ready = True
        try:
            turn = await asyncio.wait_for(self._turns.get(), self.idle_s)
        except TimeoutError:
            raise ModelError(f"the outside agent sent nothing for {self.idle_s / 60:.0f} minutes") from None
        finally:
            self.ready = False
        if turn is None:
            raise SessionCancelled()
        turn.latency_ms = (time.perf_counter() - started) * 1000
        return turn

    def interrupt(self) -> None:
        """The session was stopped: don't wait for the agent any longer."""
        self._turns.put_nowait(None)

    # -- the agent's side ----------------------------------------------------

    def act(self, action: dict[str, Any], say: str | None = None) -> None:
        tool_use = {"type": "tool_use", "id": f"ext_{uuid.uuid4().hex[:12]}", "name": "computer", "input": action}
        self._send([*_text(say), tool_use], "tool_use")

    def finish(self, summary: str) -> None:
        self._send(_text(summary), "end_turn")

    def _send(self, content: Content, stop_reason: str) -> None:
        if not self.ready:
            raise ValueError("the last action has not finished yet; call computer_wait")
        self.ready = False
        self._turns.put_nowait(ModelTurn(content=content, stop_reason=stop_reason, model=self.name))


def _text(text: str | None) -> Content:
    return [{"type": "text", "text": text.strip()}] if text and text.strip() else []
