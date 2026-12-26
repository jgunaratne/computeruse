"""Drive a Mac through the ghost-mac agent (https://github.com/jgunaratne/ghost-mac).

GhostMacAgent runs on the Mac, holds the Screen Recording and Accessibility permissions, and serves
`GET /health`, `GET /screen` (JPEG) and `POST /input` behind a bearer token. This client turns
computeruse actions into those calls; ghost-mac's own model loop is not involved.

`/input` takes positions from 0 to 1000 on both axes and has no separate button press and release, so
a press is held here until the release says whether it was a click or a drag.
"""

from __future__ import annotations

import asyncio
import io
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

import av
import httpx
import websockets
from PIL import Image

from computeruse.computer.actions import (
    Action,
    ActionResult,
    Click,
    Drag,
    KeyPress,
    MouseDown,
    MouseMove,
    MouseUp,
    Scroll,
    TypeText,
    Wait,
)
from computeruse.computer.base import Computer, ComputerError, ComputerHealth, DisplayInfo, Frame
from computeruse.computer.video import LiveVideo

MAX_WIDTH = 1920  # wider screens are captured at this width; positions are relative, so nothing else changes
SCROLL_LINES = 3  # lines per wheel click
DOUBLE_CLICK_S = 0.4  # a second click this soon after the first, on the same spot, is a double-click
START = b"\0\0\0\1"
CLICK_SLOP = 4  # a press and release closer than this (pixels) is a click

# xdotool / X11 names → the names in ghost-mac's key map.
KEY_NAMES = {
    "super": "cmd", "super_l": "cmd", "win": "cmd", "meta": "cmd", "command": "cmd", "cmd": "cmd",
    "control": "ctrl", "control_l": "ctrl", "ctrl": "ctrl",
    "option": "alt", "opt": "alt", "alt_l": "alt", "alt": "alt", "shift_l": "shift", "shift": "shift",
    "return": "return", "enter": "return", "kp_enter": "return", "esc": "escape",
    "backspace": "backspace", "delete": "forwarddelete", "del": "forwarddelete",  # X11 Delete deletes forward
    "page_up": "pageup", "prior": "pageup", "pgup": "pageup",
    "page_down": "pagedown", "next": "pagedown", "pgdn": "pagedown", "spacebar": "space",
    "minus": "-", "equal": "=", "comma": ",", "period": ".", "slash": "/", "backslash": "\\",
    "semicolon": ";", "apostrophe": "'", "quote": "'", "grave": "`", "bracketleft": "[", "bracketright": "]",
}
# US-layout characters typed with shift.
SHIFTED = dict(zip('~!@#$%^&*()_+{}|:"<>?', "`1234567890-=[]\\;',./", strict=True)) | {
    "plus": "=", "underscore": "-", "question": "/", "colon": ";", "asciitilde": "`", "exclam": "1",
}


def mac_keys(chord: str) -> list[str]:
    """"super+shift+t" → ["cmd", "shift", "t"]."""
    chord = chord.strip()
    tokens = [t.strip() for t in chord.split("+") if t.strip()]
    if chord == "+" or chord.endswith("++"):
        tokens.append("+")
    keys: list[str] = []
    for token in tokens:
        if token in SHIFTED or token.lower() in SHIFTED:
            keys += ["shift", SHIFTED.get(token) or SHIFTED[token.lower()]]
        elif len(token) == 1:
            # "shift+a" and "A" are the same key press; in "ctrl+C" models mean plain ctrl+c.
            if token.isupper() and len(tokens) == 1:
                keys.append("shift")
            keys.append(token.lower())
        else:
            keys.append(KEY_NAMES.get(token.lower(), token.lower()))
    return list(dict.fromkeys(keys))


class MacVideo(LiveVideo):
    """The H.264 stream GhostMacAgent makes for its own app: a WebSocket of parameter sets and frames."""

    def __init__(self, base_url: str, token: str | None, screenshot: Callable[[], Awaitable[Image.Image]]) -> None:
        super().__init__(screenshot)
        self._url = "ws" + base_url.rstrip("/").removeprefix("http") + "/stream"
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}

    async def _stream(self) -> None:
        codec, header = self._decoder(), b""
        try:
            async with websockets.connect(self._url, additional_headers=self._headers, max_size=None, open_timeout=8) as ws:
                while self.watched:
                    try:
                        packet = await asyncio.wait_for(ws.recv(), 2)
                    except TimeoutError:
                        continue  # nothing moves
                    if not isinstance(packet, bytes) or len(packet) < 3:
                        continue
                    if packet[0] == 1:
                        header = b"".join(START + nal for nal in split_nals(packet[1:], 2))
                    elif packet[0] == 2 and header:
                        data = b"".join(START + nal for nal in split_nals(packet[2:], 4))
                        frame = av.Packet(header + data if packet[1] & 1 else data)
                        await self._decode(codec, lambda frame=frame: [frame])
        except websockets.WebSocketException as e:
            raise ComputerError(f"the Mac's video stream ended: {e}") from e


def split_nals(data: bytes, size: int) -> list[bytes]:
    """H.264 units that are each preceded by their length, in `size` bytes."""
    nals, at = [], 0
    while at + size <= len(data):
        length = int.from_bytes(data[at:at + size], "big")
        nals.append(data[at + size:at + size + length])
        at += size + length
    return nals


class GhostMacComputer(Computer):
    name = "mac"
    live_preview = True

    def __init__(self, base_url: str, token: str | None = None, *, timeout: float = 30.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), timeout=timeout, transport=transport,
            headers={"Authorization": f"Bearer {token}"} if token else {})
        self._display = DisplayInfo(width=0, height=0)
        self._video = MacVideo(base_url, token, self._picture)
        self._pressed_at: tuple[int, int] | None = None
        self._pointer: tuple[int, int] | None = None
        self._last_click: tuple[tuple[int, int], float] | None = None

    @property
    def display(self) -> DisplayInfo:
        return self._display

    # -- lifecycle -----------------------------------------------------------

    async def _health(self) -> dict[str, Any]:
        """The agent's health report, or a ComputerError that says what to do about it."""
        try:
            r = await self._client.get("/health", timeout=8)
        except httpx.HTTPError as e:
            raise ComputerError(f"can't reach the Mac at {self._client.base_url} ({type(e).__name__}). Check that it "
                                "is awake and that GhostMacAgent is running") from e
        if r.status_code == 401:
            raise ComputerError("the Mac rejected the token. Set its token in machines.toml to the contents "
                                "of ~/.ghostmac-token on the Mac")
        try:
            data = r.json() if r.status_code == 200 else None
        except ValueError:
            data = None
        if not isinstance(data, dict) or not data.get("displayWidth"):
            raise ComputerError(f"{self._client.base_url} answered, but it is not a ghost-mac agent")
        missing = [label for key, label in (("screenRecordingGranted", "Screen Recording"),
                                            ("accessibilityGranted", "Accessibility")) if not data.get(key)]
        if missing:
            raise ComputerError(f"GhostMacAgent needs {' and '.join(missing)} permission on the Mac "
                                "(System Settings > Privacy & Security)")
        return data

    async def health(self) -> ComputerHealth:
        try:
            data = await self._health()
        except ComputerError as e:
            return ComputerHealth(ok=False, backend=self.name, detail=str(e))
        return ComputerHealth(ok=True, backend=self.name, detail=str(data.get("hostname") or "Mac"))

    async def start(self) -> None:
        data = await self._health()
        if data.get("state") in ("running", "awaitingApproval", "awaiting_approval"):
            raise ComputerError("ghost-mac is running a task of its own on this Mac. Stop it or let it finish first")
        await self._input(action="wake")
        frame = await self.screenshot()
        self._display = DisplayInfo(width=frame.width, height=frame.height)

    async def stop(self) -> None:
        await self._video.stop()
        await self._client.aclose()

    # -- screen --------------------------------------------------------------

    async def _jpeg(self, width: int, quality: float) -> bytes:
        try:
            r = await self._client.get("/screen", params={"width": width, "quality": quality})
        except httpx.HTTPError as e:
            raise ComputerError(f"screenshot failed: {type(e).__name__}: {e}") from e
        if r.status_code != 200:
            raise ComputerError(f"screenshot failed: {_message(r)}")
        return r.content

    async def screenshot(self) -> Frame:
        jpeg = await self._jpeg(MAX_WIDTH, 0.9)
        with Image.open(io.BytesIO(jpeg)) as img:
            return Frame.from_image(img.convert("RGB"))

    async def preview_jpeg(self, quality: int = 55) -> bytes:
        return await self._video.jpeg(quality)

    async def _picture(self) -> Image.Image:
        jpeg = await self._jpeg(1280, 0.8)
        with Image.open(io.BytesIO(jpeg)) as img:
            return img.convert("RGB")

    # -- input ---------------------------------------------------------------

    async def _input(self, **body: Any) -> str | None:
        """Post one input. Returns the agent's error message, or None when it worked."""
        try:
            r = await self._client.post("/input", json=body, timeout=30 + len(body.get("text") or "") * 0.03)
        except httpx.HTTPError as e:
            raise ComputerError(f"input failed: {type(e).__name__}: {e}") from e
        if r.status_code == 200:
            return None
        message = _message(r)
        if message.startswith("Unknown action"):
            return f"this Mac's ghost-mac agent is too old for {body['action'].replace('_', ' ')}; update it"
        return message

    def _norm(self, point: tuple[int, int]) -> tuple[float, float]:
        # Aim at the middle of the pixel: the agent maps 0...1000 onto the full width and height.
        w, h = self._display.size
        return (round((point[0] + 0.5) / w * 1000, 3), round((point[1] + 0.5) / h * 1000, 3))

    async def execute(self, action: Action) -> ActionResult:
        if err := self.validate_coordinates(action):
            return ActionResult.failure(err)
        t0 = time.perf_counter()
        error = await self._perform(action)
        ms = (time.perf_counter() - t0) * 1000
        if error:
            return ActionResult.failure(error, ms)
        output = None
        if action.action == "cursor_position":
            output = str(self._pointer) if self._pointer else "unknown until the pointer has been moved"
        return ActionResult(ok=True, output=output, duration_ms=ms)

    async def _perform(self, action: Action) -> str | None:
        point = getattr(action, "coordinate", None) or self._pointer
        if isinstance(action, Click):
            return await self._click(action, point)
        if isinstance(action, Drag):
            return await self._drag(tuple(action.start_coordinate), tuple(action.coordinate))
        if isinstance(action, MouseMove):
            self._pointer = tuple(action.coordinate)
            if self._pressed_at is not None:
                return None  # part of a drag, which is sent as a whole on release
            x, y = self._norm(self._pointer)
            return await self._input(action="scroll", x=x, y=y, deltaX=0, deltaY=0)  # moves, scrolls by nothing
        if isinstance(action, MouseDown):
            if point is None:
                return "left_mouse_down needs a coordinate"
            self._pressed_at = self._pointer = tuple(point)
            return None
        if isinstance(action, MouseUp):
            start, self._pressed_at = self._pressed_at, None
            if start is None or action.coordinate is None:
                return None  # nothing is held on the Mac; the server also sends this when control ends
            end = tuple(action.coordinate)
            if max(abs(end[0] - start[0]), abs(end[1] - start[1])) < CLICK_SLOP:
                return await self._point("click", start)
            return await self._drag(start, end)
        if isinstance(action, TypeText):
            return await self._type(action.text)
        if isinstance(action, KeyPress):
            keys = mac_keys(action.text)
            for _ in range(action.repeat):
                if err := await self._input(action="key", keys=keys):
                    return err
            return None
        if isinstance(action, Scroll):
            if action.text:
                return "scrolling with a modifier key is not supported on the Mac"
            lines = action.scroll_amount * SCROLL_LINES
            sign = 1 if action.scroll_direction in ("up", "left") else -1
            vertical = action.scroll_direction in ("up", "down")
            self._pointer = tuple(action.coordinate)
            x, y = self._norm(self._pointer)
            return await self._input(action="scroll", x=x, y=y, deltaX=0 if vertical else sign * lines,
                                     deltaY=sign * lines if vertical else 0)
        if isinstance(action, Wait):
            await asyncio.sleep(action.duration)
            return None
        if action.action in ("screenshot", "cursor_position"):
            return None
        return f"{action.action} is not supported on the Mac"

    async def _click(self, action: Click, point: tuple[int, int] | None) -> str | None:
        if action.text:
            return f"clicking while holding {action.text} is not supported on the Mac; use the right-click menu or a shortcut"
        kinds = {"left_click": "click", "right_click": "right_click", "double_click": "double_click",
                 "triple_click": "triple_click"}
        if action.action not in kinds:
            return f"{action.action} is not supported on the Mac"
        if point is None:
            return f"{action.action} needs a coordinate"
        return await self._point(kinds[action.action], tuple(point))

    async def _point(self, kind: str, point: tuple[int, int]) -> str | None:
        # macOS reads the click count from the event, so two separate clicks never open a file in Finder.
        # A person tapping twice on the phone arrives here as exactly that.
        last, self._last_click = self._last_click, None
        if kind == "click" and last and last[0] == point and time.monotonic() - last[1] < DOUBLE_CLICK_S:
            kind = "double_click"
        self._pointer = point
        x, y = self._norm(point)
        error = await self._input(action=kind, x=x, y=y)
        if kind == "click" and error is None:
            self._last_click = (point, time.monotonic())
        return error

    async def _drag(self, start: tuple[int, int], end: tuple[int, int]) -> str | None:
        self._pointer = end
        (x, y), (to_x, to_y) = self._norm(start), self._norm(end)
        return await self._input(action="drag", x=x, y=y, toX=to_x, toY=to_y)

    async def _type(self, text: str) -> str | None:
        # Newlines and tabs are key presses; the agent types everything else literally.
        for part in re.split(r"(\r\n|\n|\t)", text):
            if not part:
                continue
            body: dict[str, Any] = {"action": "type", "text": part}
            if part in ("\r\n", "\n", "\t"):
                body = {"action": "key", "keys": ["tab" if part == "\t" else "return"]}
            if err := await self._input(**body):
                return err
        return None


def _message(r: httpx.Response) -> str:
    try:
        return str(r.json().get("message") or r.text)
    except Exception:  # noqa: BLE001
        return r.text or f"HTTP {r.status_code}"
