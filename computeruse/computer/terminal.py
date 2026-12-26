"""A shell on another machine, over SSH, presented as a screen.

The terminal is drawn as an image and driven with the same `type` and `key` actions as any other
computer. The timeline, approvals, take-over and replay therefore work unchanged, and so does every
model. The model also gets the screen as text, so it does not have to read pixels.

Uses the system's `ssh`, with its keys and ~/.ssh/config. It never prompts: an unknown host key or a
missing login key is an error the user fixes once by hand.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import os
import pty
import re
import struct
import termios
import time
from functools import lru_cache

import pyte
from PIL import Image, ImageDraw, ImageFont

from computeruse.computer.actions import Action, ActionResult, KeyPress, Scroll, TypeText, Wait
from computeruse.computer.base import Computer, ComputerError, DisplayInfo, Frame, encode_jpeg

COLS, ROWS = 120, 34
CELL_W, CELL_H = 10, 20
BACKGROUND, FOREGROUND = "#16181d", "#d8dce4"
COLORS = {"black": "#3b4048", "red": "#f07178", "green": "#9ece6a", "brown": "#e0af68", "blue": "#7aa2f7",
          "magenta": "#bb9af7", "cyan": "#7dcfff", "white": "#d8dce4"}
FONTS = ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "/usr/share/fonts/dejavu-sans-mono-fonts/DejaVuSansMono.ttf",
         "/usr/share/fonts/TTF/DejaVuSansMono.ttf", "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
         "/System/Library/Fonts/Menlo.ttc")
APPLICATION_CURSOR = 1 << 5  # DECCKM as pyte stores private modes

KEYS = {"return": "\r", "enter": "\r", "kp_enter": "\r", "tab": "\t", "escape": "\x1b", "esc": "\x1b", "space": " ",
        "backspace": "\x7f", "delete": "\x1b[3~", "del": "\x1b[3~", "insert": "\x1b[2~", "page_up": "\x1b[5~",
        "pageup": "\x1b[5~", "prior": "\x1b[5~", "page_down": "\x1b[6~", "pagedown": "\x1b[6~", "next": "\x1b[6~",
        "minus": "-", "plus": "+", "equal": "=", "comma": ",", "period": ".", "slash": "/", "backslash": "\\",
        "semicolon": ";", "apostrophe": "'", "grave": "`", "bracketleft": "[", "bracketright": "]", "underscore": "_",
        **{f"f{i}": s for i, s in enumerate(("\x1bOP", "\x1bOQ", "\x1bOR", "\x1bOS", "\x1b[15~", "\x1b[17~", "\x1b[18~",
                                             "\x1b[19~", "\x1b[20~", "\x1b[21~", "\x1b[23~", "\x1b[24~"), 1)}}
CURSOR_KEYS = {"up": "A", "down": "B", "right": "C", "left": "D", "home": "H", "end": "F"}
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def key_bytes(chord: str, application_cursor: bool = False) -> str:
    """"ctrl+c" → "\\x03"."""
    *mods, key = [t for t in chord.strip().split("+") if t] or ["+"]
    if chord.strip().endswith("++"):
        mods, key = [*mods, key], "+"
    mods = [{"control": "ctrl", "option": "alt", "meta": "alt"}.get(m.lower(), m.lower()) for m in mods]
    if bad := [m for m in mods if m not in ("ctrl", "alt", "shift")]:
        raise ValueError(f"a terminal has no {bad[0]} key")
    name = key.lower()
    if name in CURSOR_KEYS:
        number = 1 + ("shift" in mods) + 2 * ("alt" in mods) + 4 * ("ctrl" in mods)
        if number > 1:
            return f"\x1b[1;{number}{CURSOR_KEYS[name]}"
        return ("\x1bO" if application_cursor else "\x1b[") + CURSOR_KEYS[name]
    if name == "tab" and "shift" in mods:
        return "\x1b[Z"
    text = key if len(key) == 1 else KEYS.get(name)
    if text is None:
        raise ValueError(f"unknown key {key!r}")
    if len(text) == 1:
        if "shift" in mods:
            text = text.upper()
        if "ctrl" in mods:
            text = "\x7f" if text == "?" else "\0" if text == " " else chr(ord(text.upper()) & 0x1F)
    return ("\x1b" if "alt" in mods else "") + text


@lru_cache(maxsize=1)
def _font() -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for path in FONTS:
        if os.path.exists(path):
            return ImageFont.truetype(path, 16)
    return ImageFont.load_default(15)


def _color(name: str, default: str) -> str:
    if name == "default":
        return default
    name = name.removeprefix("bright")
    return COLORS.get(name) or (f"#{name}" if re.fullmatch(r"[0-9a-f]{6}", name) else default)


class TerminalComputer(Computer):
    name = "terminal"
    live_preview = True

    def __init__(self, target: str, *, command: list[str] | None = None) -> None:
        self.target = target
        self._command = command or [
            "ssh", "-tt", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
            "-o", "ForwardAgent=no", "-o", "ClearAllForwardings=yes", "--", target]
        self._screen = pyte.HistoryScreen(COLS, ROWS, history=2000, ratio=0.5)
        self._parser = pyte.ByteStream(self._screen)
        self._proc: asyncio.subprocess.Process | None = None
        self._fd: int | None = None
        self._last_output = 0.0
        self._preview: tuple[tuple, bytes] | None = None

    @property
    def display(self) -> DisplayInfo:
        return DisplayInfo(width=COLS * CELL_W, height=ROWS * CELL_H)

    # -- lifecycle -----------------------------------------------------------

    async def start(self) -> None:
        if self._proc:
            return
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self._command, stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                env={**os.environ, "TERM": "xterm-256color"})
        except OSError as e:
            os.close(master)
            raise ComputerError(f"could not run ssh: {e}") from e
        finally:
            os.close(slave)
        os.set_blocking(master, False)
        self._fd = master
        asyncio.get_running_loop().add_reader(master, self._on_output)
        deadline = time.monotonic() + 20
        while not self.text().strip() and self._proc.returncode is None and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        await self._quiet(limit=5)
        if self._proc.returncode is not None:
            message = self._why_closed()
            await self.stop()
            raise ComputerError(message)
        if not self.text().strip():
            await self.stop()
            raise ComputerError(f"{self.target} accepted the connection but showed no prompt")

    async def stop(self) -> None:
        if self._fd is not None:
            asyncio.get_running_loop().remove_reader(self._fd)
            os.close(self._fd)
            self._fd = None
        if self._proc and self._proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), 5)
            except TimeoutError:
                self._proc.kill()

    def _why_closed(self) -> str:
        said = " ".join(self.text().split())[-300:]
        if "Host key verification failed" in said or "host key" in said.lower():
            return (f"this server does not know {self.target} yet. Connect once by hand to check its key: "
                    f"ssh {self.target}")
        if "Permission denied" in said:
            return f"{self.target} did not accept this server's SSH key. Add it with: ssh-copy-id {self.target}"
        return f"the connection to {self.target} closed: {said or 'no message'}"

    def _on_output(self) -> None:
        try:
            data = os.read(self._fd, 65536) if self._fd is not None else b""
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:  # the other side hung up
            if self._fd is not None:
                asyncio.get_running_loop().remove_reader(self._fd)
            return
        self._last_output = time.monotonic()
        self._parser.feed(data)

    async def _quiet(self, limit: float = 3.0, gap: float = 0.25) -> None:
        """Wait until output pauses, so the result of a command is on screen."""
        start = time.monotonic()
        while (now := time.monotonic()) - start < limit and now - max(start, self._last_output) < gap:
            await asyncio.sleep(0.03)

    # -- screen --------------------------------------------------------------

    def text(self) -> str:
        return "\n".join(line.rstrip() for line in self._screen.display).rstrip()

    def current_line(self) -> str:
        """The command line under the cursor, including rows it wrapped from."""
        rows = self._screen.display
        y = min(self._screen.cursor.y, ROWS - 1)
        first = y
        while first > 0 and rows[first - 1][-1] != " ":
            first -= 1
        last = y
        while last < ROWS - 1 and rows[last][-1] != " ":
            last += 1
        return "".join(rows[first:last + 1]).strip()

    async def screenshot(self) -> Frame:
        return Frame.from_image(self._draw())

    async def preview_jpeg(self, quality: int = 60) -> bytes:
        cursor = self._screen.cursor
        key = (self._last_output, cursor.x, cursor.y, self._screen.history.position)
        if self._preview is None or self._preview[0] != key:
            self._preview = (key, encode_jpeg(self._draw(), max(quality, 80)))  # text needs the quality
        return self._preview[1]

    def _draw(self) -> Image.Image:
        img = Image.new("RGB", self.display.size, BACKGROUND)
        draw, font = ImageDraw.Draw(img), _font()
        cursor = self._screen.cursor
        for y in range(ROWS):
            row = self._screen.buffer[y]
            for x in range(COLS):
                cell = row[x]
                fg, bg = _color(cell.fg, FOREGROUND), _color(cell.bg, BACKGROUND)
                if cell.reverse != (x == cursor.x and y == cursor.y and not cursor.hidden):
                    fg, bg = bg, fg
                left, top = x * CELL_W, y * CELL_H
                if bg != BACKGROUND:
                    draw.rectangle((left, top, left + CELL_W - 1, top + CELL_H - 1), fill=bg)
                if cell.data.strip():
                    draw.text((left, top), cell.data, fill=fg, font=font)
        return img

    # -- input ---------------------------------------------------------------

    def _send(self, data: str) -> None:
        if self._fd is None or self._proc is None or self._proc.returncode is not None:
            raise ComputerError(self._why_closed())
        while self._screen.history.position < self._screen.history.size:
            self._screen.next_page()  # typing returns to the live end, as in any terminal
        pending = data.encode()
        while pending:
            try:
                pending = pending[os.write(self._fd, pending):]
            except BlockingIOError:
                time.sleep(0.005)

    async def execute(self, action: Action) -> ActionResult:
        t0 = time.perf_counter()
        try:
            if isinstance(action, TypeText):
                # Only printable text: a control character could press keys the approval rules never saw.
                self._send(_CONTROL.sub("", action.text.replace("\r\n", "\n")).replace("\n", "\r"))
            elif isinstance(action, KeyPress):
                self._send(key_bytes(action.text, APPLICATION_CURSOR in self._screen.mode) * action.repeat)
            elif isinstance(action, Scroll) and action.scroll_direction in ("up", "down"):
                page = self._screen.prev_page if action.scroll_direction == "up" else self._screen.next_page
                page()
            elif isinstance(action, Wait):
                await asyncio.sleep(action.duration)
            elif action.action != "screenshot":
                return ActionResult.failure("this is a terminal: it has no pointer. Use type, key, scroll and wait")
        except ValueError as e:
            return ActionResult.failure(str(e))
        await self._quiet()
        return ActionResult(ok=True, output=f"The terminal now shows:\n{self.text()}",
                            duration_ms=(time.perf_counter() - t0) * 1000)
