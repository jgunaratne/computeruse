"""A live view made from a machine's own H.264 stream.

Video is smooth but approximate, and a decoder can hold the newest frame back. So once the picture stops moving,
one screenshot replaces it: what stands still is always sharp and up to date.
"""

from __future__ import annotations

import abc
import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable

import av
from PIL import Image

from computeruse.computer.base import ComputerError, encode_jpeg

log = logging.getLogger(__name__)
IDLE_S = 10  # stop streaming when nobody has looked for this long
SETTLE_S = 0.3
WAITING_S = 1.0  # how often to take screenshots until the video starts


class LiveVideo(abc.ABC):
    def __init__(self, screenshot: Callable[[], Awaitable[Image.Image]]) -> None:
        self._screenshot = screenshot
        self.frame: av.VideoFrame | None = None
        self.version = 0
        self.failed = False  # this machine has no video; screenshots still work
        self.still: tuple[int, float, Image.Image] | None = None  # (version it is newer than, when, picture)
        self._arrived = self._wanted = 0.0
        self._task: asyncio.Task | None = None
        self._settling: asyncio.Task | None = None
        self._jpeg: tuple[object, int, bytes] | None = None

    @abc.abstractmethod
    async def _stream(self) -> None:
        """Receive video and pass it to `_decode` until it ends or `watched` turns false."""

    @property
    def watched(self) -> bool:
        return time.monotonic() - self._wanted < IDLE_S

    async def jpeg(self, quality: int) -> bytes:
        self._wanted = time.monotonic()
        if not self.failed and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._run())
        settled = self.still is not None and self.still[0] == self.version
        if self.frame is None or self.failed:
            if not settled or self.failed or time.monotonic() - self.still[1] > WAITING_S:
                await self._settle()
            source = self.still[2]
        else:
            if not settled and time.monotonic() - self._arrived > SETTLE_S and (self._settling is None or self._settling.done()):
                self._settling = asyncio.create_task(self._settle())
            source = self.still[2] if settled else self.frame
        if self._jpeg is None or self._jpeg[0] is not source or self._jpeg[1] != quality:
            self._jpeg = (source, quality, await asyncio.to_thread(
                lambda: encode_jpeg(source if isinstance(source, Image.Image) else source.to_image(), quality)))
        return self._jpeg[2]

    async def _settle(self) -> None:
        version = self.version
        try:
            image = await self._screenshot()
        except ComputerError:
            if self.frame is None or self.failed:
                raise
            return
        self.still = (version, time.monotonic(), image)

    async def stop(self) -> None:
        tasks = [t for t in (self._task, self._settling) if t]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self) -> None:
        while self.watched:
            before = self.version
            try:
                await self._stream()
            except (OSError, ComputerError) as e:
                log.info("live video: %s: %s", type(e).__name__, e)
            if self.version == before and self.watched:
                self.failed = True
                return

    @staticmethod
    def _decoder() -> av.CodecContext:
        codec = av.CodecContext.create("h264", "r")
        codec.thread_type = "NONE"  # frame threads would hold frames back
        return codec

    async def _decode(self, codec: av.CodecContext, packets: Callable[[], list[av.Packet]]) -> None:
        def work() -> list[av.VideoFrame]:
            frames: list[av.VideoFrame] = []
            for packet in packets():
                with contextlib.suppress(av.error.InvalidDataError):  # damaged; the next key frame repairs it
                    frames += codec.decode(packet)
            return frames

        if frames := await asyncio.to_thread(work):
            self.frame, self._arrived = frames[-1], time.monotonic()
            self.version += 1
