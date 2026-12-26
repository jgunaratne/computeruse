"""Make the pictures in docs/TUTORIAL.md (`make tutorial-shots`).

Starts a server with sample machines (see tutorial_stage.py), uses the real console the way the tutorial describes, and
saves what it looks like to docs/images/. Look at the pictures afterwards: nothing here checks them.

    uv run python scripts/tutorial_shots.py [--out DIR] [--only NAME ...]
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
import tempfile
import time
from pathlib import Path

from devtools import ROOT, Page, browser_page, get_json, server
from PIL import Image
from tutorial_stage import Stage

SIZE = (1440, 900)


class Tour:
    def __init__(self, page: Page, base: str, out: Path) -> None:
        self.page, self.base, self.out = page, base, out

    # -- tools ---------------------------------------------------------------

    def api(self, method: str, path: str, body: object = None):
        return get_json(f"{self.base}/api{path}", method, body)

    async def go(self, path: str, wait: float = 1.5) -> None:
        await self.page.call("Page.navigate", url=self.base + path)
        await asyncio.sleep(wait)

    async def click(self, selector: str, text: str = "") -> None:
        """Click the first match, or the first one that contains `text`."""
        ok = await self.page.js(f"(() => {{ const e = [...document.querySelectorAll({json.dumps(selector)})]"
                                f".find(e => e.textContent.includes({json.dumps(text)})); e?.click(); return !!e; }})()")
        if not ok:
            raise RuntimeError(f"nothing to click: {selector} {text}")
        await asyncio.sleep(0.4)

    async def fill(self, selector: str, text: str) -> None:
        await self.page.js(f"document.querySelector({json.dumps(selector)}).focus()")
        await self.page.call("Input.insertText", text=text)

    async def until(self, expression: str, timeout: float = 60) -> None:
        end = time.monotonic() + timeout
        while not await self.page.js(f"!!({expression})"):
            if time.monotonic() > end:
                raise RuntimeError(f"never happened: {expression}")
            await asyncio.sleep(0.15)

    async def save(self, name: str) -> None:
        await asyncio.sleep(0.4)
        image = Image.open(io.BytesIO(await self.page.png())).convert("RGB")
        path = self.out / f"{name}.webp"
        image.save(path, quality=84, method=6)
        print(f"{path.name}  {path.stat().st_size // 1024} KB", flush=True)

    async def send(self, computer: str, text: str) -> None:
        """Start a chat the way a person does."""
        await self.go("/chats")
        await self.until("document.querySelector('#chat-computer')")
        await self.click("#chat-computer")
        await self.click(".picker-item", computer)
        await self.fill("#chat-message", text)
        await self.click("#btn-send")
        await self.until("location.pathname.split('/')[2]")

    def latest(self) -> str:
        return self.api("GET", "/sessions?limit=1")[0]["id"]

    async def finished(self, session_id: str) -> None:
        for _ in range(400):
            if self.api("GET", f"/sessions/{session_id}")["terminal"]:
                return
            await asyncio.sleep(0.15)
        raise RuntimeError(f"session {session_id} did not finish")

    # -- pictures, in the order they must be taken ---------------------------

    async def chat(self) -> None:
        await self.send("Browser", "Which three unpaid orders are the largest? Orders over $1,000 go to Dana.")
        await self.until("document.querySelectorAll('.chats-step').length >= 3")
        await asyncio.sleep(1.2)
        await self.save("chat-working")
        await self.until("document.querySelector('.chats-work')")
        await asyncio.sleep(1.8)
        await self.click("#btn-memory")
        await self.save("chat-answer")

    async def recording(self) -> None:
        await self.go(f"/sessions/{self.latest()}?step=3")
        await self.save("session-step")

    async def approval(self) -> None:
        await self.send("Proxmox host pve1", "Is the disk getting full? Make some room if it is.")
        await self.until("document.querySelector('.approval')")
        await self.save("approval")
        session = self.latest()
        self.api("POST", f"/sessions/{session}/control", {"command": "approve"})
        await self.finished(session)

    async def computers(self) -> None:
        await self.go("/chats")
        await self.until("document.querySelector('#chat-computer')")
        await self.click("#chat-computer")
        await self.page.js("document.querySelector('.picker-menu').scrollTop = 0")
        await self.save("computers")

    async def new_task(self) -> None:
        await self.go("/sessions")
        await self.fill("#task", "Download last month's invoices and list any that look wrong.")
        await self.click(".task-form summary", "Options")
        await self.save("new-task")

    async def take_control(self) -> None:
        started = self.api("POST", "/sessions", {"task": "Wait while I sign in, then carry on", "backend": "browser",
                                                 "backend_options": {"profile": "ephemeral"}})
        await self.go(f"/sessions/{started['id']}")
        await self.until("document.querySelectorAll('.ws-side .step').length >= 3")
        self.api("POST", f"/sessions/{started['id']}/control", {"command": "take_control"})
        await self.until("document.querySelector('.control-banner')")
        await asyncio.sleep(4)
        await self.save("take-control")
        self.api("POST", f"/sessions/{started['id']}/control", {"command": "cancel"})
        await self.finished(started["id"])

    async def outside_agent(self) -> None:
        def call(tool: str, **args: object) -> str:
            reply = self.api("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}})
            return reply["result"]["content"][0].get("text", "")

        session = call("computer_open", computer="simulated", task="Write down the meeting time").split(": ")[1].split()[0]
        call("computer_act", session=session, action="left_click", coordinate=[368, 724], say="Opening the Notes app.")
        call("computer_act", session=session, action="type", text="The meeting moved to 14:30, room 2.", say="Writing it down.")
        await self.go(f"/sessions/{session}")
        await self.save("outside-agent")
        call("computer_close", session=session, summary="Done")

    async def schedule(self) -> None:
        made = self.api("POST", "/schedules", {
            "title": "Morning order check", "plan": "Open the orders page and list unpaid orders over $1,000.", "target_kind": "session",
            "backend": "browser", "trigger": {"frequency": "weekly", "time_of_day": "08:30", "days_of_week": [1, 2, 3, 4, 5]}})
        await self.go(f"/schedules/{made['id']}")
        await self.save("schedule")

    async def flow(self) -> None:
        flow = self.api("POST", "/flows", {"template": "offline-demo"})
        await self.go(f"/agents/{flow['id']}")
        await self.click(".flow-toolbar .btn", "Run flow")
        await self.until("(document.querySelector('.flow-run-status .pill')?.textContent ?? 'running') !== 'running'")
        await asyncio.sleep(0.8)
        await self.save("agents")

    async def metrics(self) -> None:
        self.api("POST", "/evals/run", {"suite": "simulated-basics", "model": "scripted", "concurrency": 2})
        for _ in range(300):
            runs = self.api("GET", "/evals/runs")
            if runs and runs[0]["status"] != "running":
                break
            await asyncio.sleep(0.3)
        await self.go("/metrics")
        await self.save("metrics")

    PICTURES = (chat, recording, approval, computers, new_task, take_control, outside_agent, schedule, flow, metrics)


async def run(out: Path, only: list[str] | None) -> None:
    if not (ROOT / "web" / "dist" / "index.html").exists():
        raise SystemExit("no built UI; run `make web` first")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cu-tutorial-") as folder:
        stage = Stage(Path(folder))
        command = [sys.executable, str(Path(__file__).with_name("tutorial_stage.py"))]
        with server(Path(folder) / "server.log", command, stage.env) as base:
            async with browser_page(*SIZE) as page:
                tour = Tour(page, base, out)
                for picture in Tour.PICTURES:
                    if not only or picture.__name__ in only:
                        await picture(tour)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "images")
    parser.add_argument("--only", nargs="+", metavar="NAME", help="only these: " + ", ".join(p.__name__ for p in Tour.PICTURES))
    args = parser.parse_args()
    asyncio.run(run(args.out, args.only))


if __name__ == "__main__":
    main()
