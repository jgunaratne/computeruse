"""The live picture of a session's computer, pushed to whoever is watching."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from computeruse.computer.base import encode_jpeg

if TYPE_CHECKING:
    from computeruse.server.runner import SessionRunner


class LivePreview:
    """Sends a picture whenever the screen changed, at the configured rate (faster while a person drives)."""

    def __init__(self, runner: SessionRunner) -> None:
        self.runner = runner
        self._last: bytes | None = None
        self._viewers = 0

    async def run(self) -> None:
        spent = 0.0
        while True:
            await asyncio.sleep(max(0.005, self._interval() - spent))
            started = time.monotonic()
            await self._send_if_changed()
            spent = time.monotonic() - started

    def _interval(self) -> float:
        s = self.runner.orch.settings
        return 1.0 / max(0.5, float(s.control_preview_fps if self.runner.operator.active else s.preview_fps))

    async def _send_if_changed(self) -> None:
        before, self._viewers = self._viewers, self.runner.orch.bus.subscriber_count(self.runner.record.id)
        if self._viewers == 0:
            return
        if self._viewers > before:
            self._last = None  # someone new is watching: send a picture even if nothing moves
        try:
            jpeg = await self._capture()
        except Exception:  # noqa: BLE001 - the live view is best-effort
            return
        if jpeg != self._last:
            self._last = jpeg
            self.runner.publish_preview(jpeg)

    async def _capture(self) -> bytes:
        if getattr(self.runner.computer, "live_preview", False):  # safe to look while an action runs
            return await self._jpeg()
        async with self.runner.lock:
            return await self._jpeg()

    async def _jpeg(self) -> bytes:
        computer = self.runner.computer
        if preview := getattr(computer, "preview_jpeg", None):
            return await preview(quality=60)
        frame = await computer.screenshot()
        return await asyncio.to_thread(encode_jpeg, frame.image(), 50)
