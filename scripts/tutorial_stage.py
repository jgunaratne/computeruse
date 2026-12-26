"""The sample world behind the tutorial's pictures: a web shop, a few machines and a stand-in for the Gemini API.

Nothing here is real. The machines only answer enough to be listed, `ssh` is a local shell with harmless commands, and
"Gemini" follows the scripts below. The server, the agent loop, Chrome and the console are the real ones.

Run as a program it is the `computeruse` command, with Gemini's address pointed at the stand-in.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

GEMINI_URL = "TUTORIAL_GEMINI_URL"
THINKING_S = 1.6  # long enough to photograph the agent at work

ORDERS = [("1041", "Fjord Outdoor", 1840, "Unpaid"), ("1042", "Lindqvist AB", 212, "Paid"), ("1043", "Harbour Cafe", 96, "Unpaid"),
          ("1044", "Northwind Studio", 3275, "Unpaid"), ("1045", "Mill Street Books", 418, "Paid"), ("1046", "Pine & Co", 1290, "Unpaid"),
          ("1047", "Sato Design", 760, "Unpaid"), ("1048", "Greenway School", 2110, "Paid"), ("1049", "Atlas Repair", 150, "Unpaid")]

SHOP = """<!doctype html><meta charset=utf-8><title>Orders</title><style>
body{font:16px system-ui,sans-serif;margin:0;color:#1d2733;background:#f6f7f9}header{background:#17324d;color:#fff;padding:18px 32px;font-size:20px}
main{padding:24px 32px}button{font:inherit;padding:10px 22px;margin-right:10px;border:1px solid #b9c3cd;border-radius:6px;background:#fff}
button.on{background:#17324d;color:#fff}table{width:100%;margin-top:20px;border-collapse:collapse;background:#fff}
td,th{text-align:left;padding:13px 18px;border-bottom:1px solid #e3e7eb}th{color:#5b6875}.Unpaid{color:#b4491f}.Paid{color:#2c7a4b}
</style><header>Orders</header><main><button id=all class=on>All</button><button id=unpaid>Unpaid</button><button id=sort>Largest first</button>
<table><thead><tr><th>Order<th>Customer<th>Total<th>Status<tbody></table></main><script>
const rows=ROWS;let only=false,big=false;const $=id=>document.getElementById(id);
function draw(){let r=rows.filter(x=>!only||x[3]=="Unpaid");if(big)r=[...r].sort((a,b)=>b[2]-a[2]);
document.querySelector("tbody").innerHTML=r.map(x=>`<tr><td>${x[0]}<td>${x[1]}<td>$${x[2].toLocaleString()}<td class=${x[3]}>${x[3]}`).join("");
$("all").className=only?"":"on";$("unpaid").className=only?"on":"";$("sort").className=big?"on":""}
$("all").onclick=()=>{only=false;draw()};$("unpaid").onclick=()=>{only=true;draw()};$("sort").onclick=()=>{big=!big;draw()};draw();
// Chrome's own bars differ from one version to the next, so the page says where its buttons ended up.
const at=id=>{const r=$(id).getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2+outerHeight-innerHeight].map(Math.round)};
const tell=()=>innerHeight<outerHeight&&fetch("/spots",{method:"POST",body:JSON.stringify({unpaid:at("unpaid"),sort:at("sort")})});
onresize=tell;setTimeout(tell,300)
</script>""".replace("ROWS", json.dumps(ORDERS))

LOGIN = """<!doctype html><meta charset=utf-8><title>Sign in</title><style>body{font:16px system-ui,sans-serif;margin:0;background:#f6f7f9;
color:#1d2733}main{width:340px;margin:90px auto;padding:32px;background:#fff;border:1px solid #e3e7eb;border-radius:10px}input,button{font:inherit;
box-sizing:border-box;width:100%;padding:11px;margin-top:14px;border:1px solid #b9c3cd;border-radius:6px}button{background:#17324d;color:#fff}</style>
<main><b style="font-size:20px">Sign in to Orders</b><input placeholder=Email autofocus><input placeholder=Password type=password><button>Sign in</button></main>"""


def _act(**action: Any) -> dict[str, Any]:
    return {"functionCall": {"name": "computer", "args": action}, "thoughtSignature": "sample"}


def _thought(title: str, text: str) -> dict[str, Any]:
    return {"thought": True, "text": f"**{title}**\n\n{text}"}


def scripts(shop: str, spot: dict[str, list[int]]) -> dict[str, list[list[dict[str, Any]]]]:
    """What the stand-in model does, by a word in the task. `spot` is where the shop's buttons are on the screen."""
    return {
        "unpaid": [
            [_thought("Opening the shop", "The orders are on a web page. I'll go straight to its address."), _act(action="key", text="ctrl+l")],
            [_act(action="type", text=f"{shop}\n")],
            [_thought("Narrowing it down", "Nine orders, paid and unpaid mixed. The Unpaid button should leave only the ones I need."),
             {"text": "I'll show only the unpaid orders."}, _act(action="left_click", coordinate=spot["unpaid"])],
            [_thought("Sorting by size", "Six unpaid orders. Sorting them puts the largest on top."),
             _act(action="left_click", coordinate=spot["sort"])],
            [_thought("Reading the result", "The top three are 1044, 1041 and 1046, and all three are above $1,000."),
             {"text": "These are the three largest unpaid orders:\n\n1. **Northwind Studio**: $3,275 (order 1044)\n2. **Fjord Outdoor**: $1,840 "
                      "(order 1041)\n3. **Pine & Co**: $1,290 (order 1046)\n\nAll three are over $1,000, so they go to Dana."
                      "<remember>Orders over $1,000 go to Dana</remember>"}],
        ],
        "disk": [
            [_thought("Checking before cleaning", "First I need to know how full the disk is."), _act(action="type", text="df -h /")],
            [_act(action="key", text="Return")],
            [_thought("Making room", "91% is a lot. The system journal is the usual cause, and trimming it is safe."),
             {"text": "The disk is 91% full. I'd like to trim the system journal to 200 MB."},
             _act(action="type", text="sudo journalctl --vacuum-size=200M")],
            [_act(action="key", text="Return")],
            [{"text": "That freed 2.9 GB. The disk is now 78% full."}],
        ],
        "sign in": [[_act(action="key", text="ctrl+l")], [_act(action="type", text=f"{shop}/login\n")]]
        + [[{"text": "This page needs you to sign in. I'll wait."}, _act(action="wait", duration=2)]] * 20,
    }


class Stage:
    """Starts the sample servers and writes the files the computeruse server needs."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.shop = f"http://orders.localhost:{_serve(self._shop)}"
        self.spots = {"unpaid": [142, 192], "sort": [272, 192]}
        gemini, mac, proxmox = _serve(self._gemini), _serve(self._mac), _serve(self._proxmox)
        machines = folder / "machines.toml"
        machines.write_text(f"""
[mac.mini]
name = "Mac mini"
url = "http://127.0.0.1:{mac}"
token = "sample"
[proxmox.home]
url = "http://127.0.0.1:{proxmox}"
token_id = "sample@pve!agent"
token_secret = "sample"
[terminal.pve1]
name = "Proxmox host pve1"
ssh = "admin@pve1"
""")
        self.env = {GEMINI_URL: f"http://127.0.0.1:{gemini}/v1beta", "GEMINI_API_KEY": "sample", "COMPUTERUSE_MODEL": "gemini-4-neon",
                    "COMPUTERUSE_MACHINES_FILE": str(machines), "COMPUTERUSE_CHROME_BINARY": str(self._programs() / "chrome"),
                    "PATH": f"{folder / 'bin'}:{os.environ['PATH']}"}

    def _programs(self) -> Path:
        from devtools import find_chrome

        bin_dir, inside = self.folder / "bin", self.folder / "inside"
        for d in (bin_dir, inside):
            d.mkdir()
        done = self.folder / "vacuumed"
        programs = {
            # Without the bar that warns about the flags a sandboxed Chrome needs when the server runs as root.
            bin_dir / "chrome": f'exec "{find_chrome()}" --test-type "$@"',
            bin_dir / "adb": 'echo "List of devices attached"; echo "38061FDJ device usb:1-1 product:tokay model:Pixel_9 device:tokay"',
            bin_dir / "ssh": f'cd /tmp; PATH="{inside}:$PATH" PS1="admin@pve1:~$ " exec bash --noprofile --norc -i',
            inside / "df": f'echo "Filesystem            Size  Used Avail Use% Mounted on"\n'
                           f'[ -e "{done}" ] && echo "/dev/mapper/pve-root   22G   16G  4.7G  78% /" || echo "/dev/mapper/pve-root   22G   19G  1.8G  91% /"',
            inside / "sudo": f'touch "{done}"; echo "Vacuuming done, freed 2.9G of archived journals from /var/log/journal."',
        }
        for path, body in programs.items():
            path.write_text(f"#!/bin/bash\n{body}\n")
            path.chmod(0o755)
        return bin_dir

    # -- servers -------------------------------------------------------------

    def _shop(self, path: str, body: Any) -> str:
        if body:
            self.spots = body
        return LOGIN if path == "/login" else SHOP

    def _mac(self, path: str, body: Any) -> Any:
        return {"hostname": "mac-mini", "state": "idle", "displayWidth": 1920, "displayHeight": 1080,
                "screenRecordingGranted": True, "accessibilityGranted": True}

    def _proxmox(self, path: str, body: Any) -> Any:
        return {"data": [{"type": "qemu", "vmid": i, "name": name, "node": "pve1", "status": status}
                         for i, name, status in ((101, "windows-11", "running"), (102, "ubuntu-desktop", "running"), (103, "old-nas", "stopped"))]}

    def _gemini(self, path: str, body: Any) -> Any:
        if body is None:
            return {"models": []}
        words = json.dumps(body["contents"][0]).lower()
        plan = next((steps for word, steps in scripts(self.shop, self.spots).items() if word in words), [[{"text": "Done."}]])
        done = sum("functionCall" in part for content in body["contents"] for part in content["parts"])
        time.sleep(THINKING_S)
        return {"candidates": [{"content": {"role": "model", "parts": plan[min(done, len(plan) - 1)]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 2100 + 900 * done, "candidatesTokenCount": 85}, "modelVersion": "gemini-4-neon"}


def _serve(answer: Any) -> int:
    """An HTTP server on a free port whose every reply is what `answer(path, posted JSON or None)` returns."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            self._reply(None)

        def do_POST(self) -> None:
            self._reply(json.loads(self.rfile.read(int(self.headers["content-length"] or 0)) or b"{}"))

        def _reply(self, body: Any) -> None:
            result = answer(self.path, body)
            page = isinstance(result, str)
            data = (result if page else json.dumps(result)).encode()
            self.send_response(200)
            self.send_header("content-type", "text/html; charset=utf-8" if page else "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_port


if __name__ == "__main__":
    from computeruse.agent import gemini
    from computeruse.cli import main

    gemini.DEVELOPER_API = os.environ[GEMINI_URL]
    sys.exit(main())
