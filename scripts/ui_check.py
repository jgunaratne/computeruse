"""Drive the built console in headless Chrome and check that it behaves (`make ui-check`).

Starts a throwaway server (temporary data dir, a free port on 127.0.0.1) and, over the Chrome DevTools
protocol, renders every page, builds a flow on the Agents tab with real drag-and-drop and mouse input,
runs the offline pattern to completion, and checks a narrow window for horizontal overflow. Uncaught
page errors fail the run. Screenshots land in the output directory (default `.ui-check/`): look at them,
because layout regressions rarely show up as failed assertions.

    uv run python scripts/ui_check.py [--out DIR]

Needs a built UI (`web/dist`) and Chrome or Chromium (set CHROME_BIN to pick one).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys
from pathlib import Path

from devtools import ROOT, Page, browser_page, get_json, server

WIDE, NARROW = (1500, 950), (820, 900)


# A palette item dropped on the canvas, with a real HTML5 DragEvent sequence; true if the drop was accepted.
DROP = """(([title, fx, fy]) => {
  const item = [...document.querySelectorAll('.flow-palette-item')].find(b => b.querySelector('.flow-palette-title').textContent === title);
  const canvas = document.querySelector('.flow-canvas');
  const dt = new DataTransfer();
  item.dispatchEvent(new DragEvent('dragstart', {bubbles: true, cancelable: true, dataTransfer: dt}));
  const r = canvas.getBoundingClientRect();
  const o = {bubbles: true, cancelable: true, dataTransfer: dt, clientX: r.left + r.width * fx, clientY: r.top + r.height * fy};
  const over = canvas.dispatchEvent(new DragEvent('dragover', o));
  canvas.dispatchEvent(new DragEvent('drop', o));
  item.dispatchEvent(new DragEvent('dragend', {bubbles: true, dataTransfer: dt}));
  return !over;
})"""


async def checks(page: Page, base: str, out: Path, check) -> None:
    api = lambda method, path, body=None: get_json(f"{base}{path}", method, body)  # noqa: E731

    async def shot(name: str) -> None:
        (out / f"{name}.png").write_bytes(await page.png())

    async def goto(path: str, wait: float = 2.0) -> None:
        await page.call("Page.navigate", url=f"{base}{path}")
        await asyncio.sleep(wait)

    async def wires() -> int:
        return await page.js("document.querySelectorAll('.flow-wire:not(.ghost)').length")

    await page.size(*WIDE)

    # Every page renders its heading.
    for path, title in (
        ("/", "New task"),
        ("/schedules", "Schedules"),
        ("/metrics", "Metrics"),
        ("/evals", "Evals"),
        ("/agents", "Agents"),
    ):
        await goto(path)
        h1 = await page.js("document.querySelector('main h1, h1')?.textContent || ''")
        check(h1.strip() == title, f"{path} renders ({h1!r})")
        await shot(f"page_{title.lower().replace(' ', '_')}")

    # Schedules: add a starter schedule, open the side-pane editor, and prefill Chat from a sample prompt.
    await goto("/schedules")
    check(await page.js("document.querySelectorAll('.schedule-suggested-card').length") >= 4,
          "schedules: suggested starter cards render")
    await page.js("document.querySelectorAll('.schedule-suggested-card')[1].querySelector('.btn').click()")
    await asyncio.sleep(0.8)
    check(await page.js("document.querySelectorAll('.schedule-row-card').length") == 1,
          "schedules: adding a suggested routine creates an active schedule row")
    await page.js("document.querySelector('.schedule-row-card .schedule-card-title').click()")
    await asyncio.sleep(0.6)
    check(await page.js("!!document.querySelector('.schedule-side-pane')"),
          "schedules: clicking a schedule opens the side-pane editor")
    await shot("schedules_editor")
    await page.js("document.querySelector('.perm-prompt-chip').click()")
    await asyncio.sleep(0.4)
    check(await page.js("!!document.querySelector('.chat-panel') && document.querySelector('.chat-input')?.value.length > 10"),
          "schedules: sample prompt chip opens Chat and prefills the composer")
    await page.js("document.querySelector('.chat-head button[aria-label=\"Close assistant\"]').click()")
    await asyncio.sleep(0.2)
    await goto("/agents")

    # Agents: the start screen offers every pattern plus a blank canvas.
    check(await page.js("document.querySelectorAll('.flow-template').length") >= 2, "agents: pattern cards on the start screen")
    await page.js("[...document.querySelectorAll('.flow-template')].find(b => b.textContent.includes('Iterative loop')).click()")
    await asyncio.sleep(2.0)
    check(await page.js("location.pathname.startsWith('/agents/')"), "agents: a pattern opens as a flow")
    check(await page.js("document.querySelectorAll('.flow-node').length") == 7 and await wires() == 12,
          "agents: the iterative loop has 7 nodes and 12 wires")
    zoom = await page.js("document.querySelector('.flow-zoom-level').textContent")
    check(int(zoom.rstrip("%")) >= 60, f"agents: the pattern fits at a readable zoom ({zoom})")
    await shot("agents_iterative_loop")

    # A blank flow: palette drag-and-drop, then wiring with real mouse input.
    await page.js("document.querySelector('.flow-new > button').click()")
    await asyncio.sleep(0.3)
    await page.js("[...document.querySelectorAll('.flow-new-menu button')].find(b => b.textContent.includes('Blank canvas')).click()")
    await asyncio.sleep(2.0)
    blank_id = await page.js("location.pathname.split('/')[2]")
    accepted = await page.js(f"{DROP}(['Goal', 0.2, 0.22])")
    await page.js(f"{DROP}(['Computer agent', 0.5, 0.55])")
    await page.js(f"{DROP}(['Output', 0.8, 0.22])")
    await asyncio.sleep(0.4)
    check(accepted is True and await page.js("document.querySelectorAll('.flow-node').length") == 3,
          "agents: three palette drops make three nodes")
    a = await page.center(".flow-node.nt-goal .flow-port[data-port='task']")
    b = await page.center(".flow-node.nt-computer .flow-port[data-port='task']")
    await page.drag(*a, *b)
    await asyncio.sleep(0.2)
    c = await page.center(".flow-node.nt-computer .flow-port[data-port='result']")
    d = await page.center(".flow-node.nt-output")  # dropped on the card: its first compatible port
    await page.drag(*c, *d)
    await asyncio.sleep(0.2)
    check(await wires() == 2, "agents: two mouse drags make two wires")
    s = await page.center(".flow-node.nt-computer .flow-port[data-port='screen']")
    g = await page.center(".flow-node.nt-goal")
    await page.drag(*s, *g)
    await asyncio.sleep(0.3)
    check(await wires() == 2, "agents: a screen output cannot be wired into a text input")
    o = await page.center(".flow-node.nt-output .flow-port[data-port='screen']")
    await page.mouse("mouseMoved", *s)
    await page.mouse("mousePressed", *s, 1)
    for i in range(1, 8):
        await page.mouse("mouseMoved", s[0] + (o[0] - s[0]) * i / 10, s[1] + (o[1] - s[1]) * i / 10 + 40, 1)
    await asyncio.sleep(0.2)
    lit = await page.js("[...document.querySelectorAll('.flow-port[data-node]')].filter(p => getComputedStyle(p).opacity === '1').length")
    check(lit == 1, f"agents: while dragging, only the compatible port stays lit ({lit})")
    await shot("agents_connecting")
    await page.mouse("mouseReleased", *o)
    await asyncio.sleep(0.3)
    check(await wires() == 3, "agents: screen output wired to the output's screen input")
    head = await page.center(".flow-node.nt-computer .flow-node-head")
    await page.mouse("mousePressed", head[0] - 30, head[1], 2, "right")
    await page.mouse("mouseReleased", head[0] - 30, head[1], 0, "right")
    await asyncio.sleep(0.3)
    check(await page.js("!!document.querySelector('.flow-menu')"), "agents: right-click opens the node menu")
    await page.js("[...document.querySelectorAll('.flow-menu button')].find(b => b.textContent === 'Mute').click()")
    await asyncio.sleep(0.2)
    check(await page.js("document.querySelector('.flow-node.nt-computer').classList.contains('st-muted')"),
          "agents: Mute mutes the node")
    await page.js("document.querySelector('.flow-node.nt-computer .flow-mute').click()")
    await asyncio.sleep(1.2)  # autosave debounce
    saved = api("GET", f"/api/flows/{blank_id}")
    check(len(saved["nodes"]) == 3 and len(saved["edges"]) == 3 and not any(n["muted"] for n in saved["nodes"]),
          "agents: every edit was autosaved")
    await shot("agents_blank_wired")

    # The offline pattern runs to completion with no model or credentials.
    demo = api("POST", "/api/flows", {"template": "offline-demo"})
    await goto(f"/agents/{demo['id']}")
    await page.js("[...document.querySelectorAll('.flow-toolbar .btn')].find(b => b.textContent.includes('Run flow')).click()")
    status = None
    for _ in range(90):
        await asyncio.sleep(0.5)
        status = await page.js("document.querySelector('.flow-run-status .pill')?.textContent")
        if status and status != "running":
            break
    check(status == "completed", f"agents: the offline run completes ({status})")
    await asyncio.sleep(0.6)
    check(await page.js("document.querySelectorAll('.flow-node.nt-computer .flow-thumb img').length") == 2,
          "agents: both computer agents show their final screen")
    await shot("agents_offline_run")
    await page.js("[...document.querySelectorAll('.flow-tabs button')].find(b => b.textContent.startsWith('Run log')).click()")
    await asyncio.sleep(0.3)
    rows = await page.js("document.querySelectorAll('.flow-log-row').length")
    check(bool(rows) and rows > 8, f"agents: the run log lists the messages ({rows})")

    # Narrow windows: nothing scrolls sideways.
    # The computer picker: opens over everything, explains what is off, and works from the keyboard.
    await goto("/sessions")
    await page.js("document.querySelector('.task-form [role=tab]').click()")
    await asyncio.sleep(0.2)
    await page.js("document.querySelector('#backend').click()")
    await asyncio.sleep(0.3)
    check(await page.js("!!document.querySelector('.picker-menu:popover-open')"), "picker: opens in the top layer")
    check(await page.js("[...document.querySelectorAll('.picker-item.is-disabled')].every(e => e.querySelector('.picker-detail')?.textContent)"),
          "picker: computers that can't be used say why")
    await shot("picker")
    await page.js("document.querySelector('#backend').focus()")
    for key in ("s", "Enter"):
        for kind in ("keyDown", "keyUp"):
            await page.call("Input.dispatchKeyEvent", type=kind, key=key, code=key, text=key if len(key) == 1 and kind == "keyDown" else "")
    await asyncio.sleep(0.2)
    check(await page.js("document.querySelector('#backend').dataset.value") == "simulated" and not await page.js("!!document.querySelector('.picker-menu')"),
          "picker: type to find, Enter to choose")

    # Chats: a scripted task on the simulated computer, its memory, and a second message in the same chat.
    chat = get_json(f"{base}/api/threads", "POST", {"backend": "simulated", "model": "scripted"})["id"]
    script = [{"text": "First I wait.", "actions": [{"action": "wait", "duration": 0.2}]},
              {"text": "All done. <remember>Reports go in Documents</remember>", "done": True}]
    for text in ("Tidy the desktop", "And once more"):
        sid = get_json(f"{base}/api/threads/{chat}/messages", "POST", {"text": text, "script": script})["session_id"]
        for _ in range(100):
            if get_json(f"{base}/api/sessions/{sid}")["terminal"]:
                break
            await asyncio.sleep(0.1)
    await goto(f"/chats/{chat}")
    await asyncio.sleep(1)
    check(await page.js("document.querySelectorAll('.ws-side .msg.user').length") == 2, "chats: both messages are in the conversation")
    check(await page.js("document.querySelector('.ws-list .chat-recent-title').textContent") == "Tidy the desktop",
          "chats: named after the first message")
    check(await page.js("!document.querySelector('.ws-side').textContent.includes('<remember>')"), "chats: memory tags are not shown")
    await page.js("document.querySelector('#btn-memory').click()")
    await page.js("document.querySelector('.chats-work summary').click()")
    await asyncio.sleep(0.6)
    check(await page.js("document.querySelectorAll('.chats-note').length") == 1, "chats: the agent's note is in the memory once")
    check(await page.js("!!document.querySelector('.chats-work .chats-step')"), "chats: earlier steps load when opened")
    check(await page.js("!!document.querySelector('.ws-main .screen img')"), "chats: the last screen is shown")
    await shot("chats")

    # Sessions: the list, the recording of one session, and stepping through it.
    await goto(f"/sessions/{sid}")
    check(await page.js("document.querySelectorAll('.sessions .ws-rows .chat-recent-row').length") >= 2, "sessions: the list stays beside the open session")
    check(await page.js("!!document.querySelector('.ws-side .step')") and await page.js("!!document.querySelector('.ws-canvas img')"),
          "sessions: steps and screen of a finished session")
    await page.js("document.querySelector('.ws-side .step').click()")
    await asyncio.sleep(0.3)
    check("step=1" in await page.js("location.search") and "Step 1 of" in await page.js("document.querySelector('.ws-main .ws-bar').textContent"),
          "sessions: a step opens on the canvas and in the address")
    await shot("session_step")
    await page.js("document.querySelector('#btn-live').click()")
    wide = "document.querySelector('.ws-canvas').clientWidth"
    before = await page.js(wide)
    x, y = await page.center(".ws-handle.side")
    await page.drag(x, y, x + 60, y)
    dragged = await page.js(wide)
    check(dragged > before + 40, f"workspace: dragging the side panel's edge gives the screen room ({before} to {dragged}px)")
    await page.js("document.body.dispatchEvent(new KeyboardEvent('keydown', {key: '[', bubbles: true}))")
    await asyncio.sleep(0.2)
    check(await page.js(wide) > dragged + 100, "workspace: [ hides the list")
    await page.js("document.querySelector('.ws-dock-toggle.list').click()")
    check("step" not in await page.js("location.search"), "sessions: back to the last screen")


    await page.size(*NARROW)
    for path, name in (
        ("/", "sessions"),
        ("/chats", "new chat"),
        (f"/chats/{chat}", "chat"),
        (f"/sessions/{sid}", "session"),
        ("/schedules", "schedules"),
        (f"/agents/{demo['id']}", "agents"),
        ("/metrics", "metrics"),
        ("/evals", "evals"),
    ):
        await goto(path)
        sw, cw = await page.js("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        check(sw <= cw, f"narrow {name}: no horizontal overflow ({sw}px content in {cw}px)")
        await shot(f"narrow_{name}")


async def run(out: Path) -> int:
    failures: list[str] = []

    def check(ok: bool, label: str) -> None:
        print(("PASS " if ok else "FAIL ") + label, flush=True)
        if not ok:
            failures.append(label)

    if not (ROOT / "web" / "dist" / "index.html").exists():
        raise SystemExit("ui-check: no built UI; run `make web` first")
    out.mkdir(parents=True, exist_ok=True)
    with server(out / "server.log") as base:
        async with browser_page(*WIDE) as page:
            try:
                await checks(page, base, out, check)
            except Exception as e:  # noqa: BLE001 - a broken step is a failure, not a crash
                check(False, f"the checks stopped early: {type(e).__name__}: {e}")
                with contextlib.suppress(Exception):
                    (out / "failure.png").write_bytes(await page.png())
            check(not page.exceptions, "no uncaught errors in the page" +
                  (f": {page.exceptions[:3]}" if page.exceptions else ""))
            for msg in page.console_errors[:5]:
                print(f"note: console error: {msg[:200]}")
    print(f"\n{'FAILED: ' + str(len(failures)) if failures else 'all checks passed'} — screenshots in {out}/")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=ROOT / ".ui-check", help="screenshot directory (default .ui-check/)")
    return asyncio.run(run(parser.parse_args().out))


if __name__ == "__main__":
    sys.exit(main())
