"""A session's timeline in words, for a model that is asked about it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from computeruse.telemetry.events import Event, EventType, SessionRecord

MAX_CONTEXT_LINES = 60  # newest timeline entries attached per message
MAX_CONTEXT_CHARS = 6000
MAX_LINE_CHARS = 300
CONTEXT_MARKER = "[Session context"

Data = dict[str, Any]


def describe_event(e: Event) -> str | None:
    """One timeline line for the chat model, or None for entries that carry nothing worth telling."""
    describe = DESCRIBE.get(e.type)
    return describe(e.data) if describe else None


def _session_started(d: Data) -> str:
    display = d.get("display") or {}
    size = f", display {display['width']}×{display['height']}" if display.get("width") and display.get("height") else ""
    return f"Session started on the {d.get('backend', '?')} backend with model {d.get('model', '?')}{size}"


def _session_ended(d: Data) -> str:
    reason = f" — {d['reason']}" if d.get("reason") else ""
    final = f". Agent's final message: {d['final_text']}" if d.get("final_text") else ""
    return f"Session ended: {d.get('outcome', '?')}{reason}{final}"


def _turn_started(d: Data) -> str | None:
    if d.get("phase") != "eval_check":
        return None
    return f"Eval check {'passed' if d.get('passed') else 'failed'}: {d.get('detail') or ''}".rstrip(": ")


def _guardrail(d: Data) -> str | None:
    if d.get("decision") in (None, "allow"):
        return None
    rule = f" (rule {d['rule']})" if d.get("rule") else ""
    return f"Guardrail {d['decision']}{rule} at step {d.get('step')}: {d.get('reason') or ''}".rstrip(": ")


def _action_executed(d: Data) -> str:
    if d.get("blocked"):
        status = f"blocked: {d.get('error')}"
    elif d.get("rejected"):
        status = "rejected by the user"
    elif not d.get("ok"):
        status = f"failed: {d.get('error') or 'unknown error'}"
    elif "screen_changed" in d:
        status = "ok, screen changed" if d["screen_changed"] else "ok, screen unchanged"
    else:
        status = "ok"
    output = f"; output: {d['output']}" if d.get("output") else ""
    return f"Step {d.get('step')}: {d.get('description') or d.get('kind') or 'action'} — {status}{output}"


def _manual_action(d: Data) -> str:
    status = "ok" if d.get("ok") else f"failed: {d.get('error')}"
    return f"Operator performed: {d.get('description') or d.get('kind')} — {status}"


def _operator_control(d: Data) -> str:
    if d.get("state") == "taken":
        return "Operator took control of the mouse and keyboard"
    return "Operator released control" + (" and resumed the agent" if d.get("resumed") else "")


# Left out on purpose: model.called, model.retry, action.proposed, frame and preview are noise for a reader.
DESCRIBE: dict[EventType, Callable[[Data], str | None]] = {
    EventType.SESSION_STARTED: _session_started,
    EventType.SESSION_ENDED: _session_ended,
    EventType.SESSION_PAUSED: lambda d: f"Session paused (after step {d.get('step')})",
    EventType.SESSION_RESUMED: lambda d: f"Session resumed (step {d.get('step')})",
    EventType.TURN_STARTED: _turn_started,
    EventType.ASSISTANT_TEXT: lambda d: f"Agent: {d.get('text', '')}",
    EventType.GUARDRAIL_DECISION: _guardrail,
    EventType.APPROVAL_REQUESTED: lambda d: (
        f"Approval requested for step {d.get('step')}: {d.get('description') or d.get('kind')}"),
    EventType.APPROVAL_RESOLVED: lambda d: (
        f"Approval {'granted' if d.get('approved') else 'rejected'} for step {d.get('step')}"),
    EventType.ACTION_EXECUTED: _action_executed,
    EventType.STUCK_NUDGED: lambda d: (
        f"Stuck: '{d.get('description')}' repeated {d.get('repeats')}×; the agent was nudged to try something else"),
    EventType.USER_INSTRUCTION: lambda d: f"Operator instruction to the agent: {d.get('text', '')}",
    EventType.MANUAL_ACTION: _manual_action,
    EventType.OPERATOR_CONTROL: _operator_control,
    EventType.BUDGET_CHANGED: lambda d: (
        "Budget changed: " + ", ".join(f"{k}={v}" for k, v in (d.get("changes") or {}).items())),
    EventType.ERROR: lambda d: f"Error ({d.get('where', '?')}): {d.get('message', '')}",
}


def latest_frame(events: list[Event]) -> int | None:
    """Sequence number of the newest full-screen frame among `events` (zoom crops only as a last resort)."""
    full = [int(e.data["seq"]) for e in events if e.type == EventType.FRAME and e.data.get("seq") is not None
            and e.data.get("kind") != "zoom"]
    if full:
        return full[-1]
    crops = [int(e.data["seq"]) for e in events if e.type == EventType.FRAME and e.data.get("seq") is not None]
    return crops[-1] if crops else None


def clip(s: str, n: int) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def session_context(rec: SessionRecord, events: list[Event], *, first: bool, screenshot: str | None) -> str:
    """The context block appended to a user message.

    `events` are the session's entries the chat has not seen yet; `first` adds the task header the first
    time the session is attached; `screenshot` is the caption of an attached image, or None.
    """
    head = f"{CONTEXT_MARKER}: session {rec.id} · {rec.status.value} · {rec.steps} steps, {rec.turns} turns]"
    lines: list[str] = []
    if first:
        lines.append(f"Task: {clip(rec.task, 1000)}")
        lines.append(f"Backend: {rec.backend} · model: {rec.model}")
    entries = [clip(line, MAX_LINE_CHARS) for line in (describe_event(e) for e in events) if line]
    omitted = max(0, len(entries) - MAX_CONTEXT_LINES)
    entries = entries[len(entries) - MAX_CONTEXT_LINES:] if omitted else entries
    while entries and sum(len(x) + 1 for x in entries) > MAX_CONTEXT_CHARS:
        entries.pop(0)
        omitted += 1
    if omitted:
        lines.append(f"(… {omitted} earlier entries omitted)")
    if entries:
        lines.append("Timeline" + (" since your previous reply:" if not first else ":"))
        lines.extend(f"- {x}" for x in entries)
    elif not first:
        lines.append("No new timeline entries since your previous reply.")
    else:
        lines.append("No timeline entries yet.")
    if screenshot:
        lines.append(f"[screenshot attached: {screenshot}]")
    return "\n".join([head, *lines])
