"""One live session: the computer, the model client and the agent loop, with everything they do recorded.

The runner is also the session's control surface: pause, approve, instruct, budgets, and a person taking over.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from computeruse.agent.guardrails import GuardrailPolicy
from computeruse.agent.loop import AgentLoop, LoopResult, RunConfig, SessionController
from computeruse.agent.model import ModelClient
from computeruse.computer.actions import Action, TypeText, describe_action, parse_action
from computeruse.computer.base import Computer, ComputerError, Frame
from computeruse.server.operator import OperatorControl
from computeruse.server.preview import LivePreview
from computeruse.telemetry.events import (
    Event,
    EventType,
    Outcome,
    SessionRecord,
    SessionStatus,
    Usage,
)

if TYPE_CHECKING:
    from computeruse.server.orchestrator import Orchestrator

log = logging.getLogger("computeruse.runner")

Checker = Callable[["SessionRunner", LoopResult], Awaitable[tuple[bool | None, str]]]

STATUS_AFTER = {
    EventType.SESSION_PAUSED: SessionStatus.PAUSED,
    EventType.SESSION_RESUMED: SessionStatus.RUNNING,
    EventType.APPROVAL_REQUESTED: SessionStatus.AWAITING_APPROVAL,
    EventType.APPROVAL_RESOLVED: SessionStatus.RUNNING,
}


class SessionRunner:
    """One live session: computer + model + loop + telemetry plumbing."""

    def __init__(self, orch: Orchestrator, record: SessionRecord, computer: Computer, model: ModelClient,
                 config: RunConfig, policy: GuardrailPolicy, isolated: bool, checker: Checker | None = None) -> None:
        self.orch = orch
        self.record = record
        self.computer = computer
        self.model = model
        self.config = config
        self.policy = policy
        self.isolated = isolated
        self.checker = checker
        self.controller = SessionController(start_paused=config.start_paused)
        self.operator = OperatorControl()
        self.loop: AgentLoop | None = None
        self.task: asyncio.Task | None = None
        self.done = asyncio.Event()
        self.result: LoopResult | None = None
        self._seq = 0
        self._frame_seq = 0
        self._preview_task: asyncio.Task | None = None
        self.lock = asyncio.Lock()  # one user of the computer at a time

    # -- Recorder protocol --------------------------------------------------

    async def emit(self, type: EventType, data: dict[str, Any]) -> None:
        if type in (EventType.ASSISTANT_TEXT, EventType.SESSION_ENDED):
            key = "text" if type == EventType.ASSISTANT_TEXT else "final_text"
            if data.get(key):
                visible, notes = self.orch.threads.filter_text(self.record, data[key])
                data = {**data, key: visible or None}
                for note in notes if type == EventType.ASSISTANT_TEXT else []:
                    await self.emit(EventType.MEMORY_SAVED, {"text": note})
                if type == EventType.ASSISTANT_TEXT and not visible:
                    return
        self._seq += 1
        event = Event(session_id=self.record.id, seq=self._seq, type=type, data=data)
        self._apply(event)
        self.orch.store.append_event(event)
        self.orch.store.update_session(self.record)
        self.orch.bus.publish(event)

    def publish_preview(self, jpeg: bytes) -> None:
        """Live frames go to whoever is watching and are never stored."""
        self._seq += 1
        self.orch.bus.publish(Event(session_id=self.record.id, seq=self._seq, type=EventType.PREVIEW,
                                    data={"jpeg_b64": base64.b64encode(jpeg).decode()}))

    async def save_frame(self, frame: Frame, meta: dict[str, Any]) -> dict[str, Any]:
        self._frame_seq += 1
        seq = self._frame_seq
        await asyncio.to_thread(self.orch.store.save_frame, self.record.id, seq, frame.png)
        return {"seq": seq, "url": f"/api/sessions/{self.record.id}/frames/{seq}.png",
                "width": frame.width, "height": frame.height, "sha1": frame.sha1, **meta}

    def _apply(self, event: Event) -> None:
        r, d = self.record, event.data
        t = event.type
        if t == EventType.SESSION_STARTED:
            r.status = SessionStatus.PAUSED if self.config.start_paused else SessionStatus.RUNNING
            r.started_at = event.ts
            disp = d.get("display") or {}
            r.display_width, r.display_height = disp.get("width"), disp.get("height")
            r.live_view_url = d.get("live_view_url")
        elif t in STATUS_AFTER:
            r.status = STATUS_AFTER[t]
        elif t == EventType.MODEL_CALLED:
            r.turns = d.get("turn", r.turns) + 1
            if d.get("cumulative_cost_usd") is not None:
                r.cost_usd = d["cumulative_cost_usd"]
        elif t == EventType.ACTION_EXECUTED:
            r.steps = max(r.steps, int(d.get("step", -1)) + 1)
        elif t == EventType.SESSION_ENDED:
            self._apply_end(event)

    def _apply_end(self, event: Event) -> None:
        r, d = self.record, event.data
        outcome = Outcome(d["outcome"])
        r.outcome = outcome
        r.outcome_reason = d.get("reason")
        r.ended_at = event.ts
        r.duration_ms = d.get("duration_ms")
        r.steps, r.turns = d.get("steps", r.steps), d.get("turns", r.turns)
        r.cost_usd = d.get("cost_usd", r.cost_usd)
        if d.get("usage"):
            r.usage = Usage(**d["usage"])
        if d.get("final_text"):
            r.metadata["final_text"] = d["final_text"]
        r.status = {Outcome.CANCELLED: SessionStatus.CANCELLED,
                    Outcome.COMPLETED: SessionStatus.COMPLETED}.get(outcome, SessionStatus.FAILED)

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        self.task = asyncio.create_task(self._run(), name=f"session-{self.record.id[:8]}")

    async def _run(self) -> None:
        r = self.record
        try:
            r.status = SessionStatus.STARTING
            self.orch.store.update_session(r)
            self.orch.bus.publish(Event(session_id=r.id, seq=0, type=EventType.TURN_STARTED,
                                        data={"turn": -1, "phase": "booting computer"}))
            await self.computer.start()
            if self.computer.display.width == 0:
                raise ComputerError("computer reported a 0x0 display")
            info = getattr(self.computer, "session_info", None)
            if callable(info):
                r.metadata["computer"] = info()
            self.loop = AgentLoop(
                session_id=r.id, computer=self.computer, model=self.model, config=self.config, recorder=self,
                policy=self.policy, controller=self.controller, backend=r.backend, isolated=self.isolated,
                model_name=r.model,
            )
            self._preview_task = asyncio.create_task(LivePreview(self).run())
            self.result = await self.loop.run()
            await self._check(self.result)
        except Exception as e:  # noqa: BLE001 - boot failures end up here
            log.exception("session %s failed before/after the loop", r.id)
            if not r.status.terminal:
                await self._fail(e)
        finally:
            if self._preview_task:
                self._preview_task.cancel()
            try:
                await asyncio.wait_for(self.computer.stop(), timeout=30)
            except Exception as e:  # noqa: BLE001
                log.warning("computer stop failed for %s: %s", r.id, e)
            await self._close_model()
            if self.operator.active:  # session ended while a human was driving
                self.operator.stop()
            r.metadata.pop("operator_control", None)
            self.orch.store.update_session(r)
            self.orch.bus.close_session(r.id)
            self.done.set()
            self.orch.release(self)
            await self.orch.threads.on_done(self)

    async def _check(self, result: LoopResult) -> None:
        """Let the eval checker, if there is one, decide whether the task was really done."""
        if self.checker is None:
            return
        try:
            passed, detail = await self.checker(self, result)
        except Exception as e:  # noqa: BLE001
            passed, detail = False, f"checker crashed: {type(e).__name__}: {e}"
        self.record.eval_passed, self.record.eval_detail = passed, detail
        self.orch.store.update_session(self.record)
        await self.emit(EventType.ERROR if passed is False else EventType.TURN_STARTED,
                        {"phase": "eval_check", "passed": passed, "detail": detail})

    async def _fail(self, error: Exception) -> None:
        r, detail = self.record, f"{type(error).__name__}: {error}"
        diagnostics = getattr(self.computer, "diagnostics", None)
        if callable(diagnostics) and (extra := diagnostics()):
            detail += "\n" + extra[-1500:]
        await self.emit(EventType.ERROR, {"where": "boot", "message": detail})
        await self.emit(EventType.SESSION_ENDED, {
            "outcome": Outcome.COMPUTER_ERROR.value, "reason": detail[:500], "steps": r.steps,
            "turns": r.turns, "duration_ms": 0, "usage": r.usage.model_dump(), "cost_usd": r.cost_usd})

    async def _close_model(self) -> None:
        """Record what the model client knows about itself (e.g. the Antigravity conversation id), then release it."""
        describe = getattr(self.model, "describe", None)
        if callable(describe):
            try:
                self.record.metadata["model_client"] = describe()
            except Exception as e:  # noqa: BLE001 - metadata only
                log.debug("model describe failed for %s: %s", self.record.id, e)
        close = getattr(self.model, "aclose", None)
        if callable(close):
            try:
                await asyncio.wait_for(close(), timeout=30)
            except Exception as e:  # noqa: BLE001
                log.warning("model client close failed for %s: %s", self.record.id, e)

    # -- controls -----------------------------------------------------------

    async def control(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        c = self.controller
        if command == "take_control":
            return await self.take_control()
        if command == "release_control":
            return await self.release_control(resume=bool(payload.get("resume")))
        if command in ("resume", "step") and self.operator.active:
            await self.release_control(resume=False)  # the agent cannot share the mouse with a human
        if command == "pause":
            c.pause()
        elif command == "resume":
            c.resume()
        elif command == "step":
            c.step()
        elif command == "cancel":
            c.cancel()
            if self.task and self.loop is None:  # still booting: abort the boot
                self.task.cancel()
            if interrupt := getattr(self.model, "interrupt", None):
                interrupt()
        elif command in ("approve", "reject"):
            approval_id = payload.get("approval_id") or c.pending_approval_id
            if not approval_id or not c.resolve_approval(approval_id, command == "approve"):
                raise ValueError("no matching pending approval")
        elif command == "instruct":
            text = str(payload.get("text") or "").strip()
            if not text:
                raise ValueError("instruction text is required")
            c.instruct(text)
        elif command == "budget":
            await self.set_budget(payload)
        else:
            raise ValueError(f"unknown command {command!r}")
        return self._control_payload()

    BUDGET_KEYS = ("max_steps", "max_turns", "max_duration_s", "max_cost_usd")

    def budget(self) -> dict[str, Any]:
        """The limits the loop is enforcing right now (mirrored into the session metadata)."""
        return {k: getattr(self.config, k) for k in self.BUDGET_KEYS}

    async def set_budget(self, payload: dict[str, Any]) -> None:
        """Raise or lower budgets of a session that is still running; the loop checks them before every
        turn and after every step, so a raise lets a session that would have stopped at `max_steps` carry
        on, and a lower one ends it at the next boundary."""
        changes = {k: payload[k] for k in self.BUDGET_KEYS if payload.get(k) is not None}
        if not changes:
            raise ValueError("budget: pass at least one of " + ", ".join(self.BUDGET_KEYS))
        if "max_steps" in changes and int(changes["max_steps"]) <= self.record.steps:
            raise ValueError(f"max_steps must exceed the {self.record.steps} steps already taken "
                             "(cancel the session to stop it)")
        before = {k: getattr(self.config, k) for k in changes}
        for k, v in changes.items():
            setattr(self.config, k, v)
        self.record.metadata["budget"] = self.budget()
        await self.emit(EventType.BUDGET_CHANGED, {"changes": changes, "before": before, "budget": self.budget(),
                                                   "steps": self.record.steps, "turns": self.record.turns})

    def _control_payload(self) -> dict[str, Any]:
        return {"ok": True, "status": self.record.status.value,
                "control": self.operator.snapshot() if self.operator.active else None}

    @property
    def _agent_idle(self) -> bool:
        """True when the loop is parked at a checkpoint, i.e. it will not touch the computer."""
        return self.record.status in (SessionStatus.PAUSED, SessionStatus.AWAITING_APPROVAL)

    async def take_control(self) -> dict[str, Any]:
        """Hand the mouse and keyboard to the operator. Pauses the agent first; input is accepted as
        soon as the loop reaches its next checkpoint (the UI waits for `status == paused`)."""
        if self.record.status.terminal or self.done.is_set():
            raise ValueError("session has ended")
        if self.operator.active:
            return self._control_payload()
        self._check_takeover_allowed()
        if not self._agent_idle:
            self.controller.pause()
        self.operator.start()
        self.record.metadata["operator_control"] = {"active": True, "since": self.operator.since}
        await self.emit(EventType.OPERATOR_CONTROL, {"state": "taken", "status": self.record.status.value,
                                                     "waiting_for_pause": not self._agent_idle})
        return self._control_payload()

    def _check_takeover_allowed(self) -> None:
        if self.orch.schedules.operation_level("automation::operator_takeover") == "deny":
            raise ValueError("taking over is set to Never allow (Schedules > Agent permissions)")

    async def release_control(self, *, resume: bool = False) -> dict[str, Any]:
        """Hand control back: let go of anything still held, capture the screen the operator left
        behind, record a summary and brief the model on it before its next turn."""
        if not self.operator.active:
            raise ValueError("the operator is not in control")
        if "left" in self.operator.buttons_down:
            try:
                async with self.lock:
                    await self.computer.execute(parse_action({"action": "left_mouse_up"}))
            except Exception:  # noqa: BLE001 - best effort
                pass
        frame: Frame | None = None
        try:
            async with self.lock:
                frame = await self.computer.screenshot()
        except Exception as e:  # noqa: BLE001 - the computer may be gone; still release
            log.warning("screenshot after operator control failed for %s: %s", self.record.id, e)
        if frame is not None:
            ref = await self.save_frame(frame, {"kind": "after_control", "step": None})
            await self.emit(EventType.FRAME, ref)
            if self.loop:
                self.loop.last_frame = frame
        snap = self.operator.stop()
        self.record.metadata.pop("operator_control", None)
        if snap["inputs"]:
            self.controller.note_manual_action(snap["summary"])
        await self.emit(EventType.OPERATOR_CONTROL, {"state": "released", **snap, "resumed": resume})
        if resume:
            self.controller.resume()
        return self._control_payload()

    async def operator_input(self, payload: dict[str, Any]) -> dict[str, Any]:
        """One raw input event from the console while the operator is in control.

        Deliberately light: no settle delay, no screenshot, nothing persisted per event — pointer
        moves arrive at tens of hertz and keystrokes may be passwords. The takeover is summarised
        once, when control is released.
        """
        if not self.operator.active:
            raise ValueError("take control first")
        if not self._agent_idle:
            raise ValueError("waiting for the agent to finish its current step")
        action = parse_action(payload)
        if action.action in ("zoom", "screenshot", "cursor_position", "wait"):
            raise ValueError(f"{action.action} is not an operator input")
        async with self.lock:
            result = await self.computer.execute(action)
        self.operator.note(action, result.ok)
        return {"ok": result.ok, "error": result.error}

    async def manual_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        """One discrete operator action while the agent is paused, recorded in the timeline with the
        resulting screen (used for the console's quick "type"/"key" inputs and by the API/CLI)."""
        if not self._agent_idle:
            raise ValueError("pause the session before taking manual control")
        if not self.operator.active:
            self._check_takeover_allowed()
        action = parse_action(payload)
        async with self.lock:
            result = await self.computer.execute(action)
            await asyncio.sleep(0.3)
            frame = await self.computer.screenshot()
        ref = await self.save_frame(frame, {"kind": "manual", "step": None})
        await self.emit(EventType.FRAME, ref)
        desc = describe_operator_action(action)
        if self.operator.active:
            self.operator.note(action, result.ok)  # folded into the takeover summary
        else:
            self.controller.note_manual_action(desc)
        if self.loop:
            self.loop.last_frame = frame
        await self.emit(EventType.MANUAL_ACTION, {"description": desc, "kind": action.action, "ok": result.ok,
                                                  "error": result.error,
                                                  "coordinates": payload.get("coordinate") and [payload["coordinate"]]})
        return {"ok": result.ok, "error": result.error}


def describe_operator_action(action: Action) -> str:
    """Like `describe_action`, but never records what a human typed (it may be a password)."""
    if isinstance(action, TypeText):
        n = len(action.text)
        return f"type {n} character{'s' if n != 1 else ''}"
    return describe_action(action)
