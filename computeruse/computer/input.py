"""How a computer carries out actions: one handler per kind of action.

A backend that sends input itself derives from `InputComputer` and implements the handlers it supports. Checking
coordinates, timing, and turning a refusal into a result the model can read happen here, once.
"""

from __future__ import annotations

import asyncio
import time

from computeruse.computer.actions import (
    Action,
    ActionResult,
    Click,
    CursorPosition,
    Drag,
    HoldKey,
    KeyPress,
    MouseDown,
    MouseMove,
    MouseUp,
    Screenshot,
    Scroll,
    TypeText,
    Wait,
)
from computeruse.computer.base import Computer


class InputRefused(ValueError):
    """The computer can't do this. The message tells the model (or the person) what to do instead."""


class InputComputer(Computer):
    """Handlers return text for the model, or None. They raise `InputRefused` for what can't be done and
    `ComputerError` when the computer itself failed. A kind of action without a handler goes to `on_unsupported`."""

    async def execute(self, action: Action) -> ActionResult:
        if err := self.validate_coordinates(action):
            return ActionResult.failure(err)
        started = time.perf_counter()
        try:
            handler = getattr(self, HANDLERS.get(type(action), ""), self.on_unsupported)
            output = await handler(action)
        except ValueError as e:
            return ActionResult.failure(str(e), _ms_since(started))
        return ActionResult(ok=True, output=output, duration_ms=_ms_since(started))

    async def on_screenshot(self, action: Screenshot) -> str | None:
        return None  # the caller takes one after every action anyway

    async def on_wait(self, action: Wait) -> str | None:
        await asyncio.sleep(action.duration)
        return None

    async def on_unsupported(self, action: Action) -> str | None:
        raise InputRefused(f"{action.action} is not available on this computer")


HANDLERS: dict[type, str] = {
    Screenshot: "on_screenshot",
    CursorPosition: "on_cursor_position",
    Click: "on_click",
    Drag: "on_drag",
    MouseMove: "on_mouse_move",
    MouseDown: "on_mouse_down",
    MouseUp: "on_mouse_up",
    Scroll: "on_scroll",
    TypeText: "on_type",
    KeyPress: "on_key",
    HoldKey: "on_hold_key",
    Wait: "on_wait",
}


def _ms_since(started: float) -> float:
    return (time.perf_counter() - started) * 1000
