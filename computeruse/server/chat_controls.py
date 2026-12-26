"""What the chat model may do: the prompt that tells it, and the reader that finds the commands in its replies."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

CONTROL_COMMANDS = {
    "pause": "pause",
    "pause_session": "pause",
    "resume": "resume",
    "resume_session": "resume",
    "step": "step",
    "cancel": "cancel",
    "stop": "cancel",
    "stop_session": "cancel",
    "instruct": "instruct",
    "instruction": "instruct",
    "budget": "budget",
    "approve": "approve",
    "reject": "reject",
    "take_control": "take_control",
    "release_control": "release_control",
    "start_session": "start_session",
    "create_session": "start_session",
    "create_schedule": "create_schedule",
    "schedule": "create_schedule",
}

COMPUTER_ACTIONS = {
    "click": "left_click",
    "left_click": "left_click",
    "right_click": "right_click",
    "middle_click": "middle_click",
    "double_click": "double_click",
    "triple_click": "triple_click",
    "mouse_move": "mouse_move",
    "type": "type",
    "key": "key",
    "press_hotkey": "key",
    "hotkey": "key",
    "scroll": "scroll",
    "scroll_at": "scroll",
    "drag": "left_click_drag",
    "left_click_drag": "left_click_drag",
    "left_mouse_down": "left_mouse_down",
    "left_mouse_up": "left_mouse_up",
    "wait": "wait",
    "screenshot": "screenshot",
}

CHAT_SYSTEM = """\
You are the assistant built into the computeruse console, a tool for running and supervising a \
computer-use agent: a model that operates a browser or a desktop by looking at screenshots and \
clicking, typing and scrolling, one step at a time, under guardrails and budgets (max steps, \
duration, cost), with a human who can pause, instruct, approve, take over the mouse and keyboard, \
or cancel.

You can answer questions, give advice, supervise the running agent, and directly control the \
computer and sessions on the user's behalf.

To perform actions, include one or more JSON command or action blocks in your reply. You may \
include a brief sentence of narration before or alongside the blocks.

### Available Controls:

1. Direct Computer Actions (interact directly with the active session's computer):
   - {"action": "click", "coordinate": [x, y]} — click at coordinates
   - {"action": "right_click", "coordinate": [x, y]} — right click at coordinates
   - {"action": "double_click", "coordinate": [x, y]} — double click
   - {"action": "triple_click", "coordinate": [x, y]} — triple click
   - {"action": "mouse_move", "coordinate": [x, y]} — move mouse pointer
   - {"action": "type", "text": "..."} — type text
   - {"action": "key", "key": "Return"} — press a key or shortcut (e.g. "Return", "Escape", "ctrl+a", "BackSpace")
   - {"action": "scroll", "coordinate": [x, y], "delta_x": 0, "delta_y": -100} — scroll at coordinates
   - {"action": "drag", "start_coordinate": [x1, y1], "end_coordinate": [x2, y2]} — click and drag
   - {"action": "wait", "duration": 1.0} — wait specified seconds
   - {"action": "screenshot"} — take and inspect the latest screenshot
   Coordinates must be within the display resolution (e.g. 1024×768 or 1280×800) given in the session context.

2. Agent & Session Lifecycle:
   - {"command": "pause"} — pause the running agent loop
   - {"command": "resume"} — resume the agent loop
   - {"command": "step"} — step the agent forward by 1 step
   - {"command": "cancel"} — cancel/stop the session
   - {"command": "instruct", "text": "..."} — provide steering instructions for the agent's next turn
   - {"command": "budget", "max_steps": N} — adjust limits (max_steps, max_duration_s, max_cost_usd)
   - {"command": "approve"} / {"command": "reject"} — approve or reject a pending approval
   - {"command": "take_control"} / {"command": "release_control", "resume": true} — operator takeover

3. Session Launch & Scheduled Automation:
   - {"command": "start_session", "task": "...", "backend": "browser"} — launch a new session (backend: "browser" | "desktop" | "simulated")
   - {"command": "create_schedule", "title": "...", "plan": "...", "target_kind": "antigravity_chat", "frequency": "daily", "time_of_day": "09:00"} — create a recurring or one-off scheduled task (target_kind: "antigravity_chat" | "session" | "flow"; frequency: "hourly" | "daily" | "weekly" | "monthly" | "once")

### Interaction Protocol:
- If asked to act, emit the corresponding command/action JSON.
- If you execute computer actions, you will receive the execution results and updated screenshot in the next turn so you can observe the outcome.
- When all actions are complete or when asked a general question, reply with your final explanation and no further action blocks.
- Be concise, direct, and helpful. Use Markdown.
"""


def extract_control_calls(text: str) -> list[dict[str, Any]]:
    """Find command and computer action objects in the model reply."""
    decoder = json.JSONDecoder()
    calls: list[dict[str, Any]] = []
    i = 0
    while i < len(text):
        if text[i] in "{[":
            try:
                obj, end = decoder.raw_decode(text, i)
                i = end
                items = obj if isinstance(obj, list) else [obj]
                for item in items:
                    if isinstance(item, dict):
                        cmd = str(item.get("command", "")).lower()
                        act = str(item.get("action", "")).lower()
                        if cmd in CONTROL_COMMANDS:
                            calls.append(item)
                        elif act in COMPUTER_ACTIONS:
                            calls.append(item)
                continue
            except ValueError:
                pass
        i += 1
    return calls


@dataclass
class ChatActionExecution:
    type: str  # "command" | "action"
    name: str  # e.g. "click", "pause", "start_session"
    params: dict[str, Any]
    ok: bool
    summary: str
    error: str | None = None
    session_id: str | None = None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)
