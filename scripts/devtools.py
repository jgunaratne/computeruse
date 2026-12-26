"""A throwaway server and a headless Chrome, for the scripts that look at the console (ui_check.py, tutorial_shots.py)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent.parent


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def find_chrome() -> str:
    for name in (os.environ.get("CHROME_BIN"), "google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if name and (path := shutil.which(name) or (name if Path(name).is_file() else None)):
            return path
    raise SystemExit("Chrome or Chromium not found (set CHROME_BIN)")


def get_json(url: str, method: str = "GET", body: object = None) -> object:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, method=method, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


@contextlib.contextmanager
def server(log_path: Path, command: list[str] | None = None, env: dict[str, str] | None = None):
    """A computeruse server on a free loopback port with an empty data dir, stopped and removed on exit."""
    port, data = free_port(), Path(tempfile.mkdtemp(prefix="cu-server-"))
    full_env = {**os.environ, "COMPUTERUSE_DATA_DIR": str(data), "COMPUTERUSE_HOST": "127.0.0.1",
                "COMPUTERUSE_MODEL_DISCOVERY": "off", **(env or {})}
    full_env.pop("COMPUTERUSE_ACCESS_TOKEN", None)
    command = [*(command or [sys.executable, "-m", "computeruse.cli"]), "serve", "--host", "127.0.0.1", "--port", str(port)]
    with open(log_path, "w") as log:
        proc = subprocess.Popen(command, cwd=ROOT, env=full_env, stdout=log, stderr=subprocess.STDOUT)
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    raise SystemExit(f"the server exited early; see {log_path}")
                with contextlib.suppress(OSError):
                    get_json(f"{base}/api/health")
                    break
                time.sleep(0.2)
            else:
                raise SystemExit(f"the server did not come up; see {log_path}")
            yield base
        finally:
            proc.terminate()
            try:
                proc.wait(15)
            except subprocess.TimeoutExpired:
                proc.kill()
            shutil.rmtree(data, ignore_errors=True)


@contextlib.asynccontextmanager
async def browser_page(width: int, height: int):
    """A page in a headless Chrome of its own."""
    port, profile = free_port(), tempfile.mkdtemp(prefix="cu-chrome-")
    flags = ["--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
             f"--window-size={width},{height}", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check"]
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        flags.append("--no-sandbox")
    chrome = subprocess.Popen([find_chrome(), *flags, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            with contextlib.suppress(OSError, StopIteration, ValueError):
                target = next(t for t in get_json(f"http://127.0.0.1:{port}/json") if t["type"] == "page")
                break
            time.sleep(0.1)
        else:
            raise SystemExit("Chrome did not start")
        async with websockets.connect(target["webSocketDebuggerUrl"], max_size=None) as ws:
            page = Page(ws)
            pump = asyncio.create_task(page.pump())
            await page.call("Page.enable")
            await page.call("Runtime.enable")
            await page.size(width, height)
            yield page
            pump.cancel()
    finally:
        chrome.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            chrome.wait(10)
        shutil.rmtree(profile, ignore_errors=True)


class Page:
    """A minimal DevTools client: commands are matched to replies; page errors are collected as they come."""

    def __init__(self, ws) -> None:
        self.ws = ws
        self.seq = 0
        self.pending: dict[int, asyncio.Future] = {}
        self.exceptions: list[str] = []
        self.console_errors: list[str] = []

    async def pump(self) -> None:
        async for raw in self.ws:
            msg = json.loads(raw)
            if "id" in msg:
                fut = self.pending.pop(msg["id"], None)
                if fut is not None and not fut.done():
                    fut.set_result(msg)
            elif msg.get("method") == "Runtime.exceptionThrown":
                d = msg["params"]["exceptionDetails"]
                self.exceptions.append((d.get("exception") or {}).get("description") or d.get("text") or "?")
            elif msg.get("method") == "Runtime.consoleAPICalled" and msg["params"].get("type") == "error":
                args = msg["params"].get("args", [])
                self.console_errors.append(" ".join(str(a.get("value", a.get("description", ""))) for a in args))

    async def call(self, method: str, **params) -> dict:
        self.seq += 1
        fut = asyncio.get_running_loop().create_future()
        self.pending[self.seq] = fut
        await self.ws.send(json.dumps({"id": self.seq, "method": method, "params": params}))
        msg = await asyncio.wait_for(fut, 30)
        if "error" in msg:
            raise RuntimeError(f"{method}: {msg['error']}")
        return msg.get("result", {})

    async def js(self, expr: str):
        r = await self.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if r.get("exceptionDetails"):
            raise RuntimeError(f"evaluate failed: {r['exceptionDetails'].get('text')}: {expr[:80]}")
        return r.get("result", {}).get("value")

    async def mouse(self, kind: str, x: float, y: float, buttons: int = 0, button: str = "left") -> None:
        await self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button=button, buttons=buttons,
                        clickCount=0 if kind == "mouseMoved" else 1)

    async def drag(self, x0: float, y0: float, x1: float, y1: float, steps: int = 12) -> None:
        await self.mouse("mouseMoved", x0, y0)
        await self.mouse("mousePressed", x0, y0, 1)
        for i in range(1, steps + 1):
            await self.mouse("mouseMoved", x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps, 1)
            await asyncio.sleep(0.01)
        await self.mouse("mouseReleased", x1, y1)

    async def center(self, selector: str):
        return await self.js(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); if (!e) return null;"
                             " const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")

    async def size(self, width: int, height: int) -> None:
        await self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)

    async def png(self) -> bytes:
        return base64.b64decode((await self.call("Page.captureScreenshot", format="png"))["data"])
