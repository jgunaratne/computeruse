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
from typing import Any

import pyte
from PIL import Image, ImageDraw, ImageFont

from computeruse.computer.actions import Action, KeyPress, Screenshot, Scroll, TypeText, Wait
from computeruse.computer.base import ComputerError, DisplayInfo, Frame, encode_jpeg
from computeruse.computer.input import InputComputer, InputRefused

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


Cell = tuple[str, Any, Any]  # character, text colour, background
Row = tuple[Cell, ...]
BLANK_ROW: Row = ((" ", FOREGROUND, BACKGROUND),) * COLS


def _cell(cell: pyte.screens.Char, *, inverted: bool) -> Cell:
    fg, bg = _color(cell.fg, FOREGROUND), _color(cell.bg, BACKGROUND)
    return (cell.data, bg, fg) if cell.reverse != inverted else (cell.data, fg, bg)


def _draw_row(cells: Row) -> Image.Image:
    strip = Image.new("RGB", (COLS * CELL_W, CELL_H), BACKGROUND)
    draw, font = ImageDraw.Draw(strip), _font()
    for x, (char, fg, bg) in enumerate(cells):
        left = x * CELL_W
        if bg != BACKGROUND:
            draw.rectangle((left, 0, left + CELL_W - 1, CELL_H - 1), fill=bg)
        if char.strip():
            draw.text((left, 0), char, fill=fg, font=font)
    return strip


class TerminalComputer(InputComputer):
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
        self._rows: dict[Row, Image.Image] = {}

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
            # Drawn here, because pyte changes the screen in place; compressed in a thread. Text needs the quality.
            self._preview = (key, await asyncio.to_thread(encode_jpeg, self._draw(), max(quality, 80)))
        return self._preview[1]

    def _draw(self) -> Image.Image:
        """The screen, put together from rows drawn before: output mostly moves rows, and drawing text is slow."""
        img = Image.new("RGB", self.display.size, BACKGROUND)
        cursor = self._screen.cursor
        drawn: dict[Row, Image.Image] = {}
        for y in range(ROWS):
            row = self._screen.buffer[y]
            cursor_x = cursor.x if y == cursor.y and not cursor.hidden else None
            cells = tuple(_cell(row[x], inverted=x == cursor_x) for x in range(COLS))
            if cells == BLANK_ROW:
                continue
            strip = drawn.get(cells) or self._rows.get(cells) or _draw_row(cells)
            drawn[cells] = strip
            img.paste(strip, (0, y * CELL_H))
        self._rows = drawn  # what is on screen now is what the next picture is most likely made of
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

    def validate_coordinates(self, action: Action) -> str | None:
        return None  # there is no pointer, which says more than "outside the display"

    async def _result(self) -> str:
        await self._quiet()
        return f"The terminal now shows:\n{self.text()}"

    async def on_unsupported(self, action: Action) -> str:
        raise InputRefused("this is a terminal: it has no pointer. Use type, key, scroll and wait")

    async def on_screenshot(self, action: Screenshot) -> str:
        return await self._result()

    async def on_wait(self, action: Wait) -> str:
        await asyncio.sleep(action.duration)
        return await self._result()

    async def on_type(self, action: TypeText) -> str:
        # Only printable text: a control character could press keys the approval rules never saw.
        self._send(_CONTROL.sub("", action.text.replace("\r\n", "\n")).replace("\n", "\r"))
        return await self._result()

    async def on_key(self, action: KeyPress) -> str:
        self._send(key_bytes(action.text, APPLICATION_CURSOR in self._screen.mode) * action.repeat)
        return await self._result()

    async def on_scroll(self, action: Scroll) -> str:
        turn = {"up": self._screen.prev_page, "down": self._screen.next_page}.get(action.scroll_direction)
        if turn is None:
            return await self.on_unsupported(action)
        turn()
        return await self._result()
