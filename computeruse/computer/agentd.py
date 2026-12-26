"""A shell on another machine through agentd (https://github.com/jgunaratne/agentd), over HTTPS.

agentd runs commands as tasks and has no interactive terminal, so the line editing, the prompt and the
working directory live here. Each command runs in the directory the last one ended in. Programs that ask
questions while they run cannot be answered; use an SSH terminal for those.
"""

from __future__ import annotations

import asyncio
import re
import secrets
import shlex
from typing import Any

import httpx

from computeruse.computer.base import ComputerError
from computeruse.computer.terminal import TerminalComputer

COMMAND_TIMEOUT_MS = 30 * 60 * 1000
POLL_MS = 200


class AgentdTerminal(TerminalComputer):
    def __init__(self, url: str, token: str, *, node: str | None = None, cwd: str | None = None, label: str = "",
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        super().__init__(label or url)
        self._base = "/v1" + (f"/peers/{node}" if node else "")
        self._http = httpx.AsyncClient(base_url=url.rstrip("/"), timeout=45, transport=transport,
                                       headers={"Authorization": f"Bearer {token}"})
        self._cwd = cwd
        self._line = ""
        self._history: list[str] = []
        self._recall = 0
        self._running: asyncio.Task | None = None
        self._task_id: str | None = None
        self._host = ""

    async def _call(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        try:
            r = await self._http.request(method, f"{self._base}{path}", **kw)
        except httpx.HTTPError as e:
            raise ComputerError(f"can't reach agentd at {self._http.base_url.host} ({type(e).__name__})") from e
        try:
            body = r.json()
        except ValueError:
            raise ComputerError(f"{self._http.base_url.host} answered {r.status_code}, but not as agentd does") from None
        if r.status_code >= 400:
            error = body.get("error")
            message = error.get("message") if isinstance(error, dict) else body.get("message") or error
            raise ComputerError(f"agentd: {message or f'HTTP {r.status_code}'}")
        return body

    async def check(self) -> str | None:
        """Why this node can't be used right now, or None."""
        try:
            info = await self._call("GET", "/info", timeout=8)
            await self._call("GET", "/tasks", timeout=8)  # needs the exec scope
        except ComputerError as e:
            return str(e)
        self._host = str(info.get("name") or self.target)
        return None

    async def start(self) -> None:
        if reason := await self.check():
            raise ComputerError(reason)
        self._show(f"Connected to {self._host} through agentd.\r\n")
        self._prompt()

    async def stop(self) -> None:
        if self._task_id:
            await self._kill()
        if self._running:
            self._running.cancel()
        await self._http.aclose()

    # -- the shell -------------------------------------------------------------

    def _show(self, text: str) -> None:
        self._last_output = asyncio.get_running_loop().time()
        self._parser.feed(text.encode())

    def _prompt(self) -> None:
        self._line = ""
        self._recall = len(self._history)
        self._show(f"\x1b[32m{self._host}\x1b[0m:\x1b[34m{self._cwd or '~'}\x1b[0m$ ")

    def _replace_line(self, text: str) -> None:
        self._show("\b \b" * len(self._line) + text)
        self._line = text

    def _send(self, data: str) -> None:
        if data in ("\x1b[A", "\x1bOA", "\x1b[B", "\x1bOB") and not self._running:
            self._recall = max(0, min(len(self._history), self._recall + (-1 if data.endswith("A") else 1)))
            self._replace_line(self._history[self._recall] if self._recall < len(self._history) else "")
            return
        if data.startswith("\x1b"):
            raise ValueError("this terminal goes through agentd, which has no cursor keys or full-screen programs")
        for ch in data:
            if ch == "\x03":
                self._interrupt()
            elif self._running:
                raise ValueError("a command is still running. Wait for it, or stop it with ctrl+c")
            elif ch == "\r":
                self._show("\r\n")
                self._submit()
            elif ch in "\x7f\x08":
                if self._line:
                    self._line = self._line[:-1]
                    self._show("\b \b")
            elif ch == "\x15":
                self._replace_line("")
            elif ch >= " ":
                self._line += ch
                self._show(ch)

    def _submit(self) -> None:
        command = self._line.strip()
        if not command:
            self._prompt()
            return
        if command == "clear":
            self._show("\x1b[2J\x1b[H")
            self._prompt()
            return
        self._history.append(command)
        self._running = asyncio.create_task(self._run(command))

    def _interrupt(self) -> None:
        self._show("^C\r\n")
        if self._running:
            asyncio.get_running_loop().create_task(self._kill())
        else:
            self._prompt()

    async def _kill(self) -> None:
        task, self._task_id = self._task_id, None
        if task:
            try:
                await self._call("DELETE", f"/tasks/{task}")
            except ComputerError:
                pass  # it had already finished

    async def _run(self, command: str) -> None:
        # The last line of output reports where the command ended up, so a cd carries over.
        mark = f"__cu_{secrets.token_hex(6)}__"
        script = (f"{f'cd {shlex.quote(self._cwd)} || exit; ' if self._cwd else ''}{{ {command}\n}}; "
                  f"__s=$?; printf '\\n{mark}%s\\n' \"$PWD\"; exit $__s")
        tail = ""  # held back: may be the start of the mark
        try:
            snap = await self._call("POST", "/tasks", json={
                "command": script, "wait_ms": POLL_MS, "timeout_ms": COMMAND_TIMEOUT_MS})
            self._task_id = snap["id"]
            while True:
                tail += snap.get("stdout") or ""
                if m := re.search(rf"\n?{mark}(.*)\n", tail):
                    self._print(tail[:m.start()])
                    self._cwd, tail = m.group(1), ""
                elif "\n" in tail:
                    shown, _, rest = tail.rpartition("\n")
                    self._print(shown + "\n" if rest else shown)
                    tail = rest if rest else "\n"
                self._print(snap.get("stderr") or "")
                if snap["state"] != "running":
                    break
                snap = await self._call("GET", f"/tasks/{snap['id']}", params={
                    "stdout_offset": snap["nextStdoutOffset"], "stderr_offset": snap["nextStderrOffset"], "wait_ms": POLL_MS})
            self._print(tail.rstrip("\n"))
            if snap["state"] == "timed_out":
                self._print("\n[stopped: it ran for too long]")
        except ComputerError as e:
            self._print(f"\n[{e}]")
        finally:
            self._task_id = None
            self._running = None
            if self._screen.cursor.x:
                self._show("\r\n")
            self._prompt()

    def _print(self, text: str) -> None:
        if text:
            self._show(text.replace("\r\n", "\n").replace("\n", "\r\n"))

    def current_line(self) -> str:
        return self._line

    async def _quiet(self, limit: float = 10.0, gap: float = 0.25) -> None:
        """Wait for the command itself, which is known here, and not just for a pause in its output."""
        running = self._running
        if running:
            await asyncio.wait({running}, timeout=limit)
