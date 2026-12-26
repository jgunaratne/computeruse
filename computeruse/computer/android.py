"""An Android phone or tablet connected to this machine, driven through adb.

Every device `adb devices` lists shows up by itself. The live view decodes the phone's own H.264 screen
recording; what the model sees are screenshots, which are exact. The display keeps the shape it had when the
session started: a turned phone is fitted into it with black bars, as `screenrecord` does too, so coordinates
keep their meaning.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import re
import shlex
import shutil
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from PIL import Image

from computeruse.computer.actions import (
    Action,
    ActionResult,
    Click,
    Drag,
    HoldKey,
    KeyPress,
    MouseDown,
    MouseMove,
    MouseUp,
    Scroll,
    TypeText,
    Wait,
)
from computeruse.computer.base import (
    Computer,
    ComputerError,
    ComputerHealth,
    DisplayInfo,
    Frame,
)
from computeruse.computer.video import LiveVideo

LONG_SIDE = 1568  # larger screenshots are scaled down by the models themselves
LONG_PRESS_MS = 650
VIDEO_BITRATE = 6_000_000

KEYS = {
    "return": 66, "enter": 66, "kp_enter": 66, "tab": 61, "space": 62, "backspace": 67, "delete": 112,
    "escape": 4, "esc": 4, "back": 4, "xf86back": 4, "home": 3, "xf86homepage": 3,
    "recents": 187, "appswitch": 187, "app_switch": 187, "overview": 187, "menu": 82, "search": 84,
    "up": 19, "down": 20, "left": 21, "right": 22, "page_up": 92, "prior": 92, "page_down": 93, "next": 93, "end": 123,
    "power": 26, "wakeup": 224, "volumeup": 24, "volume_up": 24, "volumedown": 25, "volume_down": 25, "volumemute": 164,
    "minus": 69, "equal": 70, "plus": 81, "comma": 55, "period": 56, "slash": 76, "semicolon": 74, "apostrophe": 75,
    "bracketleft": 71, "bracketright": 72, "backslash": 73, "grave": 68, "at": 77,
}
MODIFIERS = {"ctrl": 113, "control": 113, "shift": 59, "alt": 57, "super": 117, "cmd": 117, "meta": 117}


@dataclass(frozen=True)
class Phone:
    serial: str
    name: str
    problem: str | None = None


async def _adb(*args: str, stdin: bytes | None = None, timeout: float = 20) -> bytes:
    try:
        p = await asyncio.create_subprocess_exec("adb", *args, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except FileNotFoundError as e:
        raise ComputerError("adb is not installed on this server") from e
    try:
        out, err = await asyncio.wait_for(p.communicate(stdin), timeout)
    except TimeoutError as e:
        raise ComputerError("the phone did not answer in time. Check its cable or Wi-Fi") from e
    finally:
        if p.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                p.kill()
    if p.returncode:
        raise ComputerError(explain((err or out).decode(errors="replace")))
    return out


def explain(message: str) -> str:
    """What to do about an adb error."""
    text = message.strip()
    if "INJECT_EVENTS" in text:
        return ("the phone does not let adb touch the screen. Turn on \"USB debugging (Security settings)\" in its Developer "
                "options, which some makers add")
    if "unauthorized" in text:
        return "unlock the phone and allow USB debugging in the message it shows"
    if re.search(r"device .*not found|offline|no devices", text):
        return "the phone is no longer connected"
    return text.splitlines()[-1].removeprefix("adb: ") if text else "adb failed without a message"


def parse_devices(output: str) -> list[Phone]:
    phones = []
    for line in output.splitlines():
        m = re.match(r"(\S+)\s+(device|unauthorized|offline|authorizing|connecting|recovery|sideload|no permissions)\b(.*)", line)
        if not m or line.startswith("* "):
            continue
        serial, state, rest = m.groups()
        model = re.search(r"\bmodel:(\S+)", rest)
        problem = {
            "device": None,
            "unauthorized": "unlock the phone and allow USB debugging in the message it shows",
            "authorizing": "waiting for the phone",
            "connecting": "waiting for the phone",
            "no permissions": "this server may not use the USB device; add its user to the plugdev group, then reconnect the phone",
        }.get(state, f"the phone is {state}")
        phones.append(Phone(serial, model.group(1).replace("_", " ") if model else serial, problem))
    return phones


async def list_phones() -> list[Phone]:
    if not shutil.which("adb"):
        return []
    return parse_devices((await _adb("devices", "-l", timeout=10)).decode(errors="replace"))


def key_command(chord: str) -> str:
    """"Home" → "input keyevent 3", "ctrl+a" → "input keycombination 113 29"."""
    *mods, name = [p.strip() for p in (chord[:-1] + "plus" if chord.endswith("+") else chord).split("+")]
    codes = []
    for part in mods:
        if part.lower() not in MODIFIERS:
            raise ValueError(f"unknown modifier {part!r}")
        codes.append(MODIFIERS[part.lower()])
    key = name.lower()
    if len(key) == 1 and "a" <= key <= "z":
        code = 29 + ord(key) - ord("a")
    elif len(key) == 1 and key.isascii() and key.isdigit():
        code = 7 + int(key)
    elif re.fullmatch(r"f([1-9]|1[0-2])", key):
        code = 130 + int(key[1:])
    elif key in KEYS:
        code = KEYS[key]
    else:
        raise ValueError(f"unknown key {name!r}. Use Back, Home, Recents, Return, BackSpace, the arrows, letters or digits")
    if not codes:
        return f"input keyevent {code}"
    return f"input keycombination {' '.join(map(str, [*codes, code]))}"


def type_commands(text: str) -> list[str]:
    commands = []
    for part in re.split(r"(\r\n|\n|\t)", text):
        if part in ("\n", "\r\n", "\t"):
            commands.append(f"input keyevent {61 if part == chr(9) else 66}")
            continue
        if any(not " " <= c <= "~" for c in part):
            raise ValueError("only plain English letters, digits and symbols can be typed on the phone")
        # `input text` reads %s as a space, so a real "%s" has to be typed in two goes.
        for piece in re.split(r"(?<=%)(?=s)", part):
            for i in range(0, len(piece), 200):
                commands.append(f"input text {shlex.quote(piece[i:i + 200].replace(' ', '%s'))}")
    return commands


class PhoneVideo(LiveVideo):
    """The phone's screen recording."""

    def __init__(self, serial: str, size: tuple[int, int], screenshot: Callable[[], Awaitable[Image.Image]]) -> None:
        super().__init__(screenshot)
        self.serial = serial
        self.size = f"{round(size[0] / 16) * 16}x{round(size[1] / 16) * 16}"

    async def _stream(self) -> None:  # Android ends a recording after three minutes; then the next one starts
        p = await asyncio.create_subprocess_exec(
            "adb", "-s", self.serial, "exec-out", f"screenrecord --output-format=h264 --size {self.size} --bit-rate {VIDEO_BITRATE} -",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        codec = self._decoder()
        assert p.stdout
        try:
            while self.watched:
                try:
                    chunk = await asyncio.wait_for(p.stdout.read(1 << 16), 2)
                except TimeoutError:
                    continue  # nothing moves
                # The end of the stream releases the frame the parser was still holding.
                await self._decode(codec, lambda data=chunk or None: codec.parse(data))
                if not chunk:
                    return
        finally:
            if p.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    p.kill()
            await p.wait()


class AndroidComputer(Computer):
    name = "android"
    live_preview = True

    def __init__(self, serial: str) -> None:
        self.serial = serial
        self._display = DisplayInfo(width=0, height=0)
        self._native = (0, 0)  # the phone's screen as it is turned now
        self._video: PhoneVideo | None = None
        self._pressed: tuple[tuple[int, int], float] | None = None
        self._pointer: tuple[int, int] | None = None
        self._stay_on: str | None = None

    @property
    def display(self) -> DisplayInfo:
        return self._display

    async def _shell(self, *commands: str, timeout: float = 30) -> str:
        # Over stdin, so that what is typed does not show up in this machine's process list.
        script = "".join(f"{c} </dev/null || exit\n" for c in commands)
        out = (await _adb("-s", self.serial, "shell", "sh", stdin=script.encode(), timeout=timeout)).decode(errors="replace")
        if "INJECT_EVENTS" in out:
            raise ComputerError(explain(out))
        return out

    # -- lifecycle -------------------------------------------------------------

    async def health(self) -> ComputerHealth:
        try:
            phone = next((p for p in await list_phones() if p.serial == self.serial), None)
        except ComputerError as e:
            return ComputerHealth(ok=False, backend=self.name, detail=str(e))
        if phone is None:
            return ComputerHealth(ok=False, backend=self.name, detail="the phone is no longer connected")
        return ComputerHealth(ok=phone.problem is None, backend=self.name, detail=phone.problem or phone.name)

    async def start(self) -> None:
        await self._shell("input keyevent 224")  # wake up
        # A phone that falls asleep while the model thinks would lock itself.
        self._stay_on = (await self._shell("settings get global stay_on_while_plugged_in")).strip()
        await self._shell("svc power stayon true")
        await asyncio.sleep(0.5)
        image = await self._capture()
        scale = min(1.0, LONG_SIDE / max(image.size))
        self._display = DisplayInfo(width=round(image.width * scale), height=round(image.height * scale))
        self._video = PhoneVideo(self.serial, self._display.size, self._picture)

    async def stop(self) -> None:
        if self._video:
            await self._video.stop()
        if self._stay_on is not None:
            value = self._stay_on if self._stay_on.isdigit() else "0"
            self._stay_on = None
            with contextlib.suppress(ComputerError):  # it may be unplugged by now
                await self._shell(f"settings put global stay_on_while_plugged_in {value}", timeout=5)

    # -- screen ----------------------------------------------------------------

    async def _capture(self) -> Image.Image:
        png = await _adb("-s", self.serial, "exec-out", "screencap -p")
        try:
            image = await asyncio.to_thread(lambda: Image.open(io.BytesIO(png)).convert("RGB"))
        except OSError as e:
            raise ComputerError("the phone returned no screenshot") from e
        self._native = image.size
        return image

    def _placement(self) -> tuple[float, int, int]:
        """How the phone's screen sits in the display: scale, left, top."""
        (w, h), (nw, nh) = self._display.size, self._native
        scale = min(w / nw, h / nh)
        return scale, round((w - nw * scale) / 2), round((h - nh * scale) / 2)

    def _fit(self, image: Image.Image) -> Image.Image:
        scale, left, top = self._placement()
        size = (min(self._display.width, round(image.width * scale)), min(self._display.height, round(image.height * scale)))
        small = image.resize(size, Image.Resampling.LANCZOS)
        if size == self._display.size:
            return small
        canvas = Image.new("RGB", self._display.size)
        canvas.paste(small, (left, top))
        return canvas

    async def screenshot(self) -> Frame:
        image = await self._picture()
        return await asyncio.to_thread(Frame.from_image, image)

    async def preview_jpeg(self, quality: int = 60) -> bytes:
        assert self._video
        return await self._video.jpeg(quality)

    async def _picture(self) -> Image.Image:
        image = await self._capture()
        return await asyncio.to_thread(self._fit, image)

    # -- input -----------------------------------------------------------------

    def _to_phone(self, point: tuple[int, int]) -> tuple[int, int]:
        scale, left, top = self._placement()
        (nw, nh) = self._native
        return (min(nw - 1, max(0, round((point[0] - left) / scale))), min(nh - 1, max(0, round((point[1] - top) / scale))))

    def _swipe(self, start: tuple[int, int], end: tuple[int, int], ms: int) -> str:
        (x0, y0), (x1, y1) = self._to_phone(start), self._to_phone(end)
        return f"input swipe {x0} {y0} {x1} {y1} {ms}"

    async def execute(self, action: Action) -> ActionResult:
        if err := self.validate_coordinates(action):
            return ActionResult.failure(err)
        t0 = time.perf_counter()
        try:
            await self._perform(action)
        except ValueError as e:
            return ActionResult.failure(str(e))
        return ActionResult(ok=True, duration_ms=(time.perf_counter() - t0) * 1000)

    async def _perform(self, action: Action) -> None:
        if isinstance(action, Click):
            if action.text:
                raise ValueError("a tap can't be combined with a key")
            point = action.coordinate or self._pointer
            if point is None:
                raise ValueError(f"{action.action} needs a coordinate")
            self._pointer = tuple(point)
            if action.action == "right_click":
                await self._shell(self._swipe(point, point, LONG_PRESS_MS))
                return
            if action.action == "middle_click":
                raise ValueError("a phone has no middle click")
            x, y = self._to_phone(point)
            times = {"double_click": 2, "triple_click": 3}.get(action.action, 1)
            # Starting `input` takes a while, so repeated taps overlap to land within the double-tap time.
            taps = [f"sleep {i * 0.12:.2f}; input tap {x} {y}" for i in range(times)]
            await self._shell(f"input tap {x} {y}" if times == 1 else "{ " + " ".join(f"({t}) &" for t in taps) + " wait; }")
        elif isinstance(action, Drag):
            await self._shell(self._swipe(action.start_coordinate, action.coordinate, 400))
        elif isinstance(action, Scroll):
            await self._scroll(action)
        elif isinstance(action, TypeText):
            await self._shell(*type_commands(action.text), timeout=30 + len(action.text) * 0.05)
        elif isinstance(action, KeyPress):
            await self._shell(*[key_command(action.text)] * action.repeat, timeout=30 + action.repeat)
        elif isinstance(action, HoldKey):
            raise ValueError("holding a key is not available on a phone")
        elif isinstance(action, Wait):
            await asyncio.sleep(action.duration)
        elif isinstance(action, MouseDown):
            point = action.coordinate or self._pointer
            if point is None:
                raise ValueError("left_mouse_down needs a coordinate")
            self._pressed, self._pointer = (tuple(point), time.monotonic()), tuple(point)
        elif isinstance(action, MouseMove):
            self._pointer = tuple(action.coordinate)
        elif isinstance(action, MouseUp):
            # A finger is replayed once it is lifted: a tap, a long press or a swipe, as fast as it was made.
            pressed, self._pressed = self._pressed, None
            if pressed and action.coordinate:
                start, at = pressed
                end, held = tuple(action.coordinate), int((time.monotonic() - at) * 1000)
                if max(abs(end[0] - start[0]), abs(end[1] - start[1])) < 8:
                    end = start
                await self._shell(self._swipe(start, end, min(3000, max(60, held))))

    async def _scroll(self, action: Scroll) -> None:
        w, h = self._display.size
        sideways = action.scroll_direction in ("left", "right")
        length, x, y = (w if sideways else h), *action.coordinate
        travel = min(round(length * 0.6), action.scroll_amount * round(length * 0.07))
        if not travel:
            return
        towards_start = action.scroll_direction in ("down", "right")  # the finger moves against the content
        margin = round(length * 0.12)  # swipes from the edge belong to the system
        at = x if sideways else y
        low, high = margin, length - margin
        start = min(high, max(low + travel, at)) if towards_start else max(low, min(high - travel, at))
        end = start - travel if towards_start else start + travel
        points = ((start, y), (end, y)) if sideways else ((x, start), (x, end))
        await self._shell(self._swipe(*points, 250 + travel // 2))

