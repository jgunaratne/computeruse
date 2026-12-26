"""Drive a screen over VNC (the RFB protocol, RFC 6143).

Only what QEMU's server needs: no or password authentication, raw, copy-rect and zlib updates, and
screen size changes. The transport is a byte stream, so the same client works over a TCP socket or
Proxmox's WebSocket.
"""

from __future__ import annotations

import abc
import asyncio
import contextlib
import logging
import struct
import time
import zlib

from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
from cryptography.hazmat.primitives.ciphers import Cipher, modes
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
from computeruse.computer.base import Computer, ComputerError, DisplayInfo, Frame, encode_jpeg
from computeruse.computer.keys import KeyError_, keysym_for_char, parse_chord

log = logging.getLogger(__name__)

RAW, COPY_RECT, ZLIB, DESKTOP_SIZE = 0, 1, 6, -223
LEFT, MIDDLE, RIGHT = 1, 2, 4
WHEEL = {"up": 8, "down": 16, "left": 32, "right": 64}
SHIFT = 0xFFE1
SHIFTED = set('ABCDEFGHIJKLMNOPQRSTUVWXYZ~!@#$%^&*()_+{}|:"<>?')
KEY_DELAY = 0.012  # the emulated PS/2 keyboard has a 16-byte buffer and drops what does not fit
UPDATE_INTERVAL = 1 / 30


class ByteStream(abc.ABC):
    @abc.abstractmethod
    async def read(self, n: int) -> bytes: ...

    @abc.abstractmethod
    async def write(self, data: bytes) -> None: ...

    @abc.abstractmethod
    async def close(self) -> None: ...


class TcpStream(ByteStream):
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._r, self._w = reader, writer

    @classmethod
    async def connect(cls, host: str, port: int) -> TcpStream:
        return cls(*await asyncio.open_connection(host, port))

    async def read(self, n: int) -> bytes:
        return await self._r.readexactly(n)

    async def write(self, data: bytes) -> None:
        self._w.write(data)
        await self._w.drain()

    async def close(self) -> None:
        self._w.close()


class WebSocketStream(ByteStream):
    def __init__(self, ws) -> None:
        self._ws = ws
        self._buffer = bytearray()

    async def read(self, n: int) -> bytes:
        while len(self._buffer) < n:
            message = await self._ws.recv()
            self._buffer += message.encode("latin-1") if isinstance(message, str) else message
        data = bytes(self._buffer[:n])
        del self._buffer[:n]
        return data

    async def write(self, data: bytes) -> None:
        await self._ws.send(data)

    async def close(self) -> None:
        await self._ws.close()


def vnc_response(password: str, challenge: bytes) -> bytes:
    """DES of the challenge, keyed by the first 8 characters with the bits of each byte reversed."""
    key = bytes(int(f"{b:08b}"[::-1], 2) for b in password.encode("latin-1")[:8].ljust(8, b"\0"))
    enc = Cipher(TripleDES(key * 3), modes.ECB()).encryptor()  # noqa: S305 - fixed by the protocol
    return enc.update(challenge) + enc.finalize()


class VncClient:
    def __init__(self, stream: ByteStream) -> None:
        self._s = stream
        self._inflate = zlib.decompressobj()
        self._screen = Image.new("RGB", (1, 1))
        self._reader: asyncio.Task | None = None
        self._first = asyncio.Event()
        self._write_lock = asyncio.Lock()
        self.error: str | None = None
        self.version = 0  # grows with every change on screen

    async def open(self, password: str | None) -> None:
        version = await self._s.read(12)
        if not version.startswith(b"RFB 003."):
            raise ComputerError("the console did not answer with the VNC protocol")
        await self._s.write(b"RFB 003.008\n")
        count = (await self._s.read(1))[0]
        if count == 0:
            raise ComputerError(f"the console refused the connection: {await self._text()}")
        kinds = await self._s.read(count)
        if 2 in kinds and password is not None:
            await self._s.write(b"\x02")
            await self._s.write(vnc_response(password, await self._s.read(16)))
        elif 1 in kinds:
            await self._s.write(b"\x01")
        else:
            raise ComputerError(f"the console wants an unsupported kind of sign-in ({', '.join(map(str, kinds))})")
        if struct.unpack(">I", await self._s.read(4))[0] != 0:
            raise ComputerError(f"the console rejected the sign-in: {await self._text()}")
        await self._s.write(b"\x01")  # shared: leave an open Proxmox console window connected
        w, h = struct.unpack(">HH", await self._s.read(4))
        await self._s.read(16)
        await self._text()  # the desktop's name
        self._screen = Image.new("RGB", (w, h))
        # 32-bit little-endian pixels, blue in the lowest byte.
        await self._s.write(struct.pack(">Bxxx" + "BBBBHHHBBBxxx", 0, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0))
        encodings = (ZLIB, COPY_RECT, RAW, DESKTOP_SIZE)
        await self._s.write(struct.pack(f">BxH{len(encodings)}i", 2, len(encodings), *encodings))
        await self._request(incremental=False)
        self._reader = asyncio.create_task(self._read_loop())
        try:
            await asyncio.wait_for(self._first.wait(), 15)
        except TimeoutError:
            raise ComputerError("the console sent no picture") from None
        if self.error:
            raise ComputerError(self.error)

    async def close(self) -> None:
        if self._reader:
            self._reader.cancel()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._s.close(), 3)

    @property
    def size(self) -> tuple[int, int]:
        return self._screen.size

    def image(self) -> Image.Image:
        return self._screen.copy()

    async def pointer(self, x: int, y: int, buttons: int) -> None:
        await self._send(struct.pack(">BBHH", 5, buttons, x, y))

    async def key(self, keysym: int, down: bool) -> None:
        await self._send(struct.pack(">BBxxI", 4, down, keysym))

    async def _send(self, data: bytes) -> None:
        if self.error:
            raise ComputerError(self.error)
        try:
            async with self._write_lock:
                await self._s.write(data)
        except Exception as e:  # noqa: BLE001 - each transport has its own closed errors
            self.error = self.error or f"the console connection closed ({type(e).__name__})"
            raise ComputerError(self.error) from e

    async def _text(self) -> str:
        n = struct.unpack(">I", await self._s.read(4))[0]
        return (await self._s.read(min(n, 65536))).decode("latin-1")

    async def _request(self, incremental: bool) -> None:
        await self._send(struct.pack(">BBHHHH", 3, incremental, 0, 0, *self.size))

    async def _read_loop(self) -> None:
        try:
            while True:
                kind = (await self._s.read(1))[0]
                if kind == 0:
                    resized = await self._update()
                    self.version += 1
                    self._first.set()
                    await asyncio.sleep(UPDATE_INTERVAL)
                    await self._request(incremental=not resized)
                elif kind == 1:  # colour map: unused with true colour
                    _, n = struct.unpack(">xHH", await self._s.read(5))
                    await self._s.read(6 * n)
                elif kind == 3:  # the guest's clipboard
                    await self._s.read(3)
                    await self._text()
                elif kind != 2:  # 2 is the bell
                    raise ComputerError(f"unexpected VNC message {kind}")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self.error = self.error or f"the console connection closed ({type(e).__name__})"
            self._first.set()

    async def _update(self) -> bool:
        resized = False
        for _ in range(struct.unpack(">xH", await self._s.read(3))[0]):
            x, y, w, h, encoding = struct.unpack(">HHHHi", await self._s.read(12))
            if encoding == DESKTOP_SIZE:
                self._screen = Image.new("RGB", (max(1, w), max(1, h)))
                resized = True
            elif encoding == COPY_RECT:
                sx, sy = struct.unpack(">HH", await self._s.read(4))
                self._screen.paste(self._screen.crop((sx, sy, sx + w, sy + h)), (x, y))
            elif encoding in (RAW, ZLIB):
                if encoding == RAW:
                    pixels = await self._s.read(w * h * 4)
                else:
                    data = await self._s.read(struct.unpack(">I", await self._s.read(4))[0])
                    pixels = self._inflate.decompress(data)
                if w and h:
                    self._screen.paste(Image.frombuffer("RGB", (w, h), pixels, "raw", "BGRX", 0, 1), (x, y))
            else:
                raise ComputerError(f"unexpected VNC encoding {encoding}")
        return resized


class VncComputer(Computer):
    """A computer behind a VNC server. Subclasses say how to connect."""

    name = "vm"
    live_preview = True

    def __init__(self) -> None:
        self._vnc: VncClient | None = None
        self._connecting = asyncio.Lock()
        self._display = DisplayInfo(width=0, height=0)
        self._pointer = (0, 0)
        self._buttons = 0
        self._preview: tuple[tuple[int, int], bytes] | None = None

    @abc.abstractmethod
    async def _connect(self) -> tuple[ByteStream, str | None]:
        """Open a connection. Returns the stream and the VNC password, if any."""

    @property
    def display(self) -> DisplayInfo:
        return self._display

    async def _client(self) -> VncClient:
        """The live connection, reopened if it dropped (Proxmox ends consoles when a VM restarts or migrates)."""
        if self._vnc and not self._vnc.error:
            return self._vnc
        async with self._connecting:  # the live view and an action may both find it closed
            if self._vnc and not self._vnc.error:
                return self._vnc
            return await self._reconnect()

    async def _reconnect(self) -> VncClient:
        if self._vnc:
            await self._vnc.close()
            self._vnc = None
        stream, password = await self._connect()
        client = VncClient(stream)
        try:
            await client.open(password)
        except ComputerError:
            await client.close()
            raise
        except Exception as e:  # noqa: BLE001
            await client.close()
            raise ComputerError(f"the console connection failed: {type(e).__name__}: {e}") from e
        self._vnc, self._buttons = client, 0
        return client

    async def start(self) -> None:
        client = await self._client()
        w, h = client.size
        # A blank screen may be a sleeping one: nudge the pointer, then size the display.
        await client.pointer(w // 2, h // 2, 0)
        await asyncio.sleep(0.5)
        self._display = DisplayInfo(width=client.size[0], height=client.size[1])
        self._pointer = (w // 2, h // 2)

    async def stop(self) -> None:
        if self._vnc:
            await self._vnc.close()
            self._vnc = None

    async def screenshot(self) -> Frame:
        img = (await self._client()).image()
        # Guests change resolution (booting, signing in). The session keeps the size it started with.
        if self._display.width and img.size != self._display.size:
            img = img.resize(self._display.size)
        return Frame.from_image(img)

    async def preview_jpeg(self, quality: int = 60) -> bytes:
        client = await self._client()
        key = (id(client), client.version)
        if self._preview is None or self._preview[0] != key:
            self._preview = (key, await asyncio.to_thread(encode_jpeg, client.image(), quality))
        return self._preview[1]

    async def execute(self, action: Action) -> ActionResult:
        if err := self.validate_coordinates(action):
            return ActionResult.failure(err)
        t0 = time.perf_counter()
        try:
            output = await self._perform(await self._client(), action)
        except (KeyError_, ValueError) as e:
            return ActionResult.failure(str(e))
        return ActionResult(ok=True, output=output, duration_ms=(time.perf_counter() - t0) * 1000)

    async def _move(self, c: VncClient, point: tuple[int, int] | None, buttons: int | None = None) -> None:
        if point is not None:
            self._pointer = (int(point[0]), int(point[1]))
        if buttons is not None:
            self._buttons = buttons
        (x, y), (w, h), (gw, gh) = self._pointer, self._display.size, c.size
        await c.pointer(min(gw - 1, round(x * gw / w)), min(gh - 1, round(y * gh / h)), self._buttons)

    @contextlib.asynccontextmanager
    async def _held(self, c: VncClient, keysyms: list[int]):
        try:
            for k in keysyms:
                await c.key(k, True)
                await asyncio.sleep(KEY_DELAY)
            yield
        finally:
            for k in reversed(keysyms):
                await c.key(k, False)
                await asyncio.sleep(KEY_DELAY)

    async def _perform(self, c: VncClient, action: Action) -> str | None:
        if isinstance(action, Click):
            button = {"right_click": RIGHT, "middle_click": MIDDLE}.get(action.action, LEFT)
            times = {"double_click": 2, "triple_click": 3}.get(action.action, 1)
            async with self._held(c, parse_chord(action.text) if action.text else []):
                await self._move(c, action.coordinate, 0)
                await asyncio.sleep(0.03)
                for _ in range(times):
                    await self._move(c, None, button)
                    await asyncio.sleep(0.04)
                    await self._move(c, None, 0)
                    await asyncio.sleep(0.04)
        elif isinstance(action, Drag):
            (x0, y0), (x1, y1) = action.start_coordinate, action.coordinate
            await self._move(c, (x0, y0), 0)
            await asyncio.sleep(0.03)
            await self._move(c, None, LEFT)
            for i in range(1, 13):
                await asyncio.sleep(0.02)
                await self._move(c, (round(x0 + (x1 - x0) * i / 12), round(y0 + (y1 - y0) * i / 12)))
            await asyncio.sleep(0.04)
            await self._move(c, None, 0)
        elif isinstance(action, MouseMove):
            await self._move(c, action.coordinate)
        elif isinstance(action, MouseDown):
            await self._move(c, action.coordinate)
            await self._move(c, None, LEFT)
        elif isinstance(action, MouseUp):
            await self._move(c, action.coordinate)
            await self._move(c, None, 0)
        elif isinstance(action, Scroll):
            async with self._held(c, parse_chord(action.text) if action.text else []):
                await self._move(c, action.coordinate, 0)
                for _ in range(action.scroll_amount):
                    await self._move(c, None, WHEEL[action.scroll_direction])
                    await self._move(c, None, 0)
                    await asyncio.sleep(0.02)
        elif isinstance(action, TypeText):
            await self._type(c, action.text)
        elif isinstance(action, KeyPress):
            *held, key = parse_chord(action.text)
            for _ in range(action.repeat):
                async with self._held(c, [*held, key]):
                    await asyncio.sleep(0.02)
        elif isinstance(action, HoldKey):
            async with self._held(c, parse_chord(action.text)):
                await asyncio.sleep(action.duration)
        elif isinstance(action, Wait):
            await asyncio.sleep(action.duration)
        elif action.action == "cursor_position":
            return str(self._pointer)
        return None

    async def _type(self, c: VncClient, text: str) -> None:
        text = text.replace("\r\n", "\n")
        if bad := sorted({ch for ch in text if ch not in "\n\t" and not " " <= ch <= "~"}):
            raise ValueError(f"a VM console only takes keys on a US keyboard, so {' '.join(bad)} can't be typed")
        for ch in text:
            async with self._held(c, [SHIFT] if ch in SHIFTED else []):
                async with self._held(c, [keysym_for_char(ch)]):
                    pass
