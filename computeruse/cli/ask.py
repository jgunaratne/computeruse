"""`computeruse ask`: give a task to the running server and follow it. Made for other agents to call (docs/REMOTE.md)."""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Iterator
from typing import Any

import httpx

from computeruse.cli.settings import settings_from

POLL_S = 1.0


def add_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("text", help="what to do")
    p.add_argument("--on", default="browser", help="the computer to use, e.g. mac:mini or terminal:pve1")
    p.add_argument("--model", "-m")
    p.add_argument("--chat", help="continue this chat instead of starting one")
    p.add_argument("--server", help="default: the server on this machine")


class ServerError(RuntimeError):
    """The server answered, and said no."""


class ServerClient:
    """The few API calls this command needs."""

    def __init__(self, http: httpx.Client) -> None:
        self._http = http

    def start_chat(self, backend: str, model: str | None) -> str:
        return self._call("POST", "/api/threads", json={"backend": backend, "model": model})["id"]

    def send(self, thread_id: str, text: str) -> dict[str, Any]:
        return self._call("POST", f"/api/threads/{thread_id}/messages", json={"text": text})

    def follow(self, session_id: str) -> Iterator[dict[str, Any]]:
        """The session's events as they happen, up to the one that ends it."""
        after = -1
        while True:
            for event in self._call("GET", f"/api/sessions/{session_id}/events", params={"after": after}):
                after = event["seq"]
                yield event
                if event["type"] == "session.ended":
                    return
            time.sleep(POLL_S)

    def _call(self, method: str, path: str, **kw: Any) -> Any:
        r = self._http.request(method, path, **kw)
        if r.status_code >= 400:
            is_json = "json" in r.headers.get("content-type", "")
            raise ServerError(str(r.json().get("detail") if is_json else r.text))
        return r.json()


def describe(event: dict[str, Any]) -> str | None:
    data = event["data"]
    if event["type"] == "action.executed":
        failed = "" if data.get("ok") else f" (failed: {data.get('error')})"
        return f"- {data.get('description')}{failed}"
    if event["type"] == "approval.requested":
        return f"- waiting for a person to approve: {data.get('reason')}"
    return None


def run(args: argparse.Namespace) -> int:
    s = settings_from(args)
    base = (args.server or f"http://127.0.0.1:{s.port}").rstrip("/")
    headers = {"Authorization": f"Bearer {s.access_token}"} if s.access_token else {}
    try:
        with httpx.Client(base_url=base, headers=headers, timeout=60) as http:
            end = _ask(ServerClient(http), args)
    except ServerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except httpx.HTTPError as e:
        print(f"error: no computeruse server at {base} ({type(e).__name__})", file=sys.stderr)
        return 1
    print(f"\n{end.get('final_text') or end.get('reason') or end.get('outcome')}")
    return 0 if end.get("outcome") == "completed" else 1


def _ask(server: ServerClient, args: argparse.Namespace) -> dict[str, Any]:
    """Send the task and print what happens. Returns how the session ended."""
    thread_id = args.chat or server.start_chat(args.on, args.model)
    sent = server.send(thread_id, args.text)
    print(f"chat {thread_id}, working on {sent['thread']['backend']} with {sent['thread']['model']}", flush=True)
    event: dict[str, Any] = {}
    for event in server.follow(sent["session_id"]):
        if line := describe(event):
            print(line, flush=True)
    return event["data"]
