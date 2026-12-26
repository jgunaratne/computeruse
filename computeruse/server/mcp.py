"""Model Context Protocol endpoint: lets an outside agent (Antigravity, for one) use the computers here.

`POST /api/mcp` takes one JSON-RPC request and answers with one JSON body; there is no MCP session to keep. agentd
offers the same tools in its own MCP server, so an agent connected to a node needs nothing else (docs/REMOTE.md).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from computeruse import __version__
from computeruse.agent.external import Content
from computeruse.agent.prompts import computer_tool_schema
from computeruse.computer.base import ComputerError
from computeruse.server.external import ExternalAgents

log = logging.getLogger("computeruse.mcp")
router = APIRouter()

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")  # newest first
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602

INSTRUCTIONS = """\
The computer_* tools use real computers through their screen, mouse and keyboard. Call computer_list, then computer_open \
with what you intend to do: it returns a session id and a screenshot. Send one action at a time with computer_act; each \
returns a fresh screenshot, and coordinates are pixels in the latest one. Say in a few words what you are doing, because \
a person may be watching. Some actions wait for that person's approval. Finish with computer_close."""


# Antigravity keeps a tool's pictures in files and shows its model only their paths. It also does not pass
# INSTRUCTIONS on, so what matters is said in the descriptions.
SEE_THE_SCREEN = ("Look at the screenshot before you go on: if you get the path of a file instead of a picture, open that file "
                  "first (view_file).")


class RpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class Tool:
    name: str
    description: str
    run: Callable[[ExternalAgents, dict[str, Any]], Awaitable[Content]]
    properties: dict[str, Any] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    read_only: bool = False

    def listing(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description,
                "inputSchema": {"type": "object", "properties": self.properties, "required": list(self.required)},
                "annotations": {"readOnlyHint": self.read_only}}


# -- tools ---------------------------------------------------------------------


async def _list(agents: ExternalAgents, args: dict[str, Any]) -> Content:
    return [_text(json.dumps(await agents.computers(), ensure_ascii=False, indent=1))]


async def _open(agents: ExternalAgents, args: dict[str, Any]) -> Content:
    session_id, seen = await agents.open(args["computer"], args["task"])
    return [_text(f"Session id: {session_id}"), *seen]


async def _act(agents: ExternalAgents, args: dict[str, Any]) -> Content:
    action = {k: v for k, v in args.items() if k in ACTIONS}  # some clients add fields of their own
    return await agents.act(args["session"], action, args.get("say"))


async def _wait(agents: ExternalAgents, args: dict[str, Any]) -> Content:
    return await agents.wait(args["session"])


async def _close(agents: ExternalAgents, args: dict[str, Any]) -> Content:
    await agents.close(args["session"], args["summary"])
    return [_text("Closed.")]


SESSION = {"type": "string", "description": "The session id from computer_open."}
ACTIONS = computer_tool_schema((0, 0))["input_schema"]["properties"]
TOOLS = {tool.name: tool for tool in (
    Tool("computer_list", "List the computers that can be used right now: browsers, desktops, virtual machines, "
         "phones and terminals. Start here, then call computer_open.", _list, read_only=True),
    Tool("computer_open", "Start using a computer. Returns a session id for the other computer_* tools and a screenshot. "
         + SEE_THE_SCREEN + " Finish with computer_close.", _open,
         {"computer": {"type": "string", "description": "A computer's id from computer_list, e.g. browser or mac:mini."},
          "task": {"type": "string", "description": "What you intend to do, in one sentence. People see it as the session's name."}},
         ("computer", "task")),
    Tool("computer_act", "Do one thing on the computer and get a fresh screenshot. " + SEE_THE_SCREEN + " Coordinates are "
         "pixels in it. Some actions wait for a person's approval. Give `action` and what it needs: clicks, "
         "mouse_move and scroll take `coordinate`; left_click_drag also `start_coordinate`; type takes `text`; key takes a "
         "chord in `text` such as Return or ctrl+l, and optionally `repeat`; scroll takes `scroll_direction` and "
         "`scroll_amount`; wait takes `duration`; zoom magnifies a `region`. A terminal takes type, key, scroll and wait.", _act,
         {"session": SESSION, **ACTIONS,
          "say": {"type": "string", "description": "What you are doing and why, in a few words, for the person watching."}},
         ("session", "action")),
    Tool("computer_wait", "Get the result of an action that was not done yet, for example because a person has to approve it.",
         _wait, {"session": SESSION}, ("session",), read_only=True),
    Tool("computer_close", "Stop using the computer, so that others can.", _close,
         {"session": SESSION, "summary": {"type": "string", "description": "What came of it. People see it as the result."}},
         ("session", "summary")),
)}


def _text(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def to_mcp(content: Content) -> tuple[list[dict[str, Any]], bool]:
    """Canonical transcript blocks as MCP content, and whether one of them reports an error."""
    out: list[dict[str, Any]] = []
    failed = False
    for block in content:
        if block["type"] == "tool_result":
            inner, inner_failed = to_mcp(block["content"])
            out += inner
            failed = failed or inner_failed or bool(block.get("is_error"))
        elif block["type"] == "image":
            out.append({"type": "image", "data": block["source"]["data"], "mimeType": block["source"]["media_type"]})
        else:
            out.append(_text(block["text"]))
    return out, failed


async def call_tool(agents: ExternalAgents, params: dict[str, Any]) -> dict[str, Any]:
    tool, args = TOOLS.get(params.get("name", "")), params.get("arguments") or {}
    if tool is None or not isinstance(args, dict):
        raise RpcError(INVALID_PARAMS, f"unknown tool: {params.get('name')}" if tool is None else "arguments must be an object")
    try:
        if missing := [k for k in tool.required if not isinstance(args.get(k), str) or not args[k].strip()]:
            raise ValueError(f"missing: {', '.join(missing)}")
        content, failed = to_mcp(await tool.run(agents, args))
    except (ValueError, KeyError, RuntimeError, ComputerError) as e:  # the agent can read this and correct itself
        content, failed = [_text(str(e.args[0]) if e.args else str(e))], True
    return {"content": content, "isError": failed}


# -- protocol ------------------------------------------------------------------


@router.post("/api/mcp", include_in_schema=False)
async def mcp(request: Request) -> Response:
    # A web page can post plain text to this machine without asking; JSON makes the browser ask first.
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return JSONResponse({"detail": "send application/json"}, status_code=415)
    try:
        message = await request.json()
    except ValueError:
        return _error(None, PARSE_ERROR, "the body is not valid JSON", status=400)
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return _error(None, INVALID_REQUEST, "send one JSON-RPC 2.0 request", status=400)
    if message.get("id") is None:
        return Response(status_code=202)  # a notification: nothing to answer
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    try:
        result = await _handle(request.app.state.orch.external, message["method"], params)
    except RpcError as e:
        return _error(message["id"], e.code, str(e))
    return JSONResponse({"jsonrpc": "2.0", "id": message["id"], "result": result})


async def _handle(agents: ExternalAgents, method: str, params: dict[str, Any]) -> dict[str, Any]:
    if method == "initialize":
        wanted = params.get("protocolVersion")
        return {"protocolVersion": wanted if wanted in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {}}, "serverInfo": {"name": "computeruse", "version": __version__},
                "instructions": INSTRUCTIONS}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [tool.listing() for tool in TOOLS.values()]}
    if method == "tools/call":
        return await call_tool(agents, params)
    raise RpcError(METHOD_NOT_FOUND, f"method not found: {method}")


def _error(request_id: Any, code: int, message: str, status: int = 200) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}, status_code=status)
