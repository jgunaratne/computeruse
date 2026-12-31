"""The server's services, and how a session is put together: which computer, model, limits and guardrails.

What happens inside a session is in `runner.py`.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from computeruse.agent.external import ExternalModelClient
from computeruse.agent.guardrails import GuardrailPolicy, TerminalCommands
from computeruse.agent.loop import RunConfig
from computeruse.agent.model import (
    ModelClient,
    ReplayModelClient,
    ScriptedModelClient,
)
from computeruse.agent.providers import ModelCatalog
from computeruse.computer.base import Computer
from computeruse.computer.machines import REAL_MACHINES, backend_kind
from computeruse.computer.registry import BackendRegistry
from computeruse.computer.terminal import TerminalComputer
from computeruse.config import Settings
from computeruse.flows.engine import FlowService
from computeruse.schedules.engine import ScheduleService
from computeruse.server.chat import ChatService
from computeruse.server.external import ExternalAgents
from computeruse.server.runner import Checker, SessionRunner
from computeruse.server.threads import CONTEXT_TURNS, ThreadService
from computeruse.telemetry.bus import EventBus
from computeruse.telemetry.events import (
    Event,
    EventType,
    SessionRecord,
    set_pricing_overrides,
)
from computeruse.telemetry.store import Store

log = logging.getLogger("computeruse.orchestrator")


class Orchestrator:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.store = Store(settings.data_dir)
        self.bus = EventBus()
        self.registry = BackendRegistry(settings)
        self.catalog = ModelCatalog(settings)
        self.chat = ChatService(self)
        self.threads = ThreadService(self)
        self.flows = FlowService(self)
        self.external = ExternalAgents(self)
        self.schedules = ScheduleService(self)
        self.runners: dict[str, SessionRunner] = {}
        self._desktop_lock = asyncio.Lock()
        set_pricing_overrides(settings.pricing_overrides)
        interrupted = self.store.mark_interrupted()
        if interrupted:
            log.warning("marked %d sessions interrupted by a previous run", interrupted)
        for provider, st in self.catalog.refresh().items():
            log.info("model provider %s: %s", provider, st.reason)

    # -- construction helpers --------------------------------------------------

    def make_policy(self, overrides: dict[str, Any] | None = None, backend: str = "",
                    computer: Computer | None = None) -> GuardrailPolicy:
        """Guardrails for one session. Overrides can only tighten the global settings:
        extra blocked domains/keys are unioned, an allowlist replaces/narrows the global one."""
        s, o = self.settings, overrides or {}
        allowed = list(o.get("allowed_domains") or s.allowed_domains)
        if s.allowed_domains and o.get("allowed_domains"):
            allowed = [d for d in o["allowed_domains"] if d in s.allowed_domains] or list(s.allowed_domains)
        kind = backend_kind(backend)
        terminal = None
        if isinstance(computer, TerminalComputer):
            machine = self.registry.machine(backend)
            terminal = TerminalCommands(
                computer.current_line, ask_always=bool(machine) and machine.options.get("approve") == "all",
                commands=self.schedules.operation_level("system::terminal_commands"),
                destructive=self.schedules.operation_level("system::destructive_actions"))
        return GuardrailPolicy.default(
            blocked_keys=[*s.blocked_keys, *o.get("blocked_keys", [])],
            desktop_blocked_keys=s.mac_blocked_keys if kind == "mac" else s.desktop_blocked_keys,
            allowed_domains=allowed,
            blocked_domains=[*s.blocked_domains, *o.get("blocked_domains", [])],
            max_type_length=min(s.max_type_length, int(o.get("max_type_length") or s.max_type_length)),
            operation_permissions=self.schedules.permission_values(),
            terminal=terminal,
        )

    def make_model(self, name: str, computer: Computer, script: list[dict[str, Any]] | None = None) -> ModelClient:
        if name == ExternalModelClient.name:
            return ExternalModelClient()
        if name == "scripted":
            if not script:
                raise ValueError("model 'scripted' requires a script (pick a demo task or provide one)")
            locator = getattr(computer, "locate", None)
            return ScriptedModelClient(script, locator=locator, latency_ms=250)
        if name.startswith("replay:"):
            source = name.split(":", 1)[1]
            events = self.store.get_events(source, types=[EventType.MODEL_CALLED.value])
            if not events:
                raise ValueError(f"no recorded model turns for session {source}")
            return ReplayModelClient([e.data.get("content", []) for e in events], source)
        return self.catalog.make(name)

    def make_config(self, task: str, overrides: dict[str, Any] | None = None, backend: str = "") -> RunConfig:
        s = self.settings
        cfg = RunConfig(
            task=task, max_steps=s.default_max_steps, max_duration_s=s.default_max_duration_s,
            max_cost_usd=s.default_max_cost_usd, screenshot_history=s.screenshot_history,
            settle_ms=s.settle_ms, stuck_threshold=s.stuck_threshold, max_tokens=s.max_tokens,
            tool_version=s.tool_version, approval_timeout_s=s.approval_timeout_s,
        )
        if backend == "simulated":
            cfg.settle_ms, cfg.settle_checks = 0, 0
        for k, v in (overrides or {}).items():
            if v is not None and hasattr(cfg, k):
                setattr(cfg, k, v)
        return cfg

    # -- sessions -----------------------------------------------------------------

    async def create_session(self, *, task: str, backend: str, model: str, overrides: dict[str, Any] | None = None,
                             script: list[dict[str, Any]] | None = None, tags: list[str] | None = None,
                             backend_options: dict[str, Any] | None = None, eval_run_id: str | None = None,
                             eval_task_id: str | None = None, checker: Checker | None = None,
                             autostart: bool = True, metadata: dict[str, Any] | None = None,
                             guardrails: dict[str, Any] | None = None) -> SessionRecord:
        await self.registry.refresh()
        info = self.registry.info(backend)
        if not info.available:
            raise ValueError(f"backend {backend!r} unavailable: {info.reason}")
        if backend_kind(backend) in REAL_MACHINES and any(r.record.backend == backend and not r.done.is_set()
                                        for r in self.runners.values()):
            raise ValueError(f"another task is already using {info.label}. Wait for it to finish, or stop it")
        computer = self.registry.create(backend, backend_options)
        model_client = self.make_model(model, computer, script)
        config = self.make_config(task, overrides, backend)
        meta = dict(metadata or {})
        if guardrails:
            meta["guardrails"] = guardrails
        meta["budget"] = {k: getattr(config, k) for k in SessionRunner.BUDGET_KEYS}
        record = SessionRecord(
            id=uuid.uuid4().hex[:12], task=task, backend=backend, model=model, tags=tags or [],
            eval_run_id=eval_run_id, eval_task_id=eval_task_id, metadata=meta,
        )
        self.store.create_session(record)
        runner = SessionRunner(self, record, computer, model_client, config, self.make_policy(guardrails, backend, computer),
                               isolated=info.isolated, checker=checker)
        self.runners[record.id] = runner
        if autostart:
            runner.start()
        return record

    def release(self, runner: SessionRunner) -> None:
        # Keep finished runners around briefly so late websocket joins still get history fast.
        asyncio.get_event_loop().call_later(120, self.runners.pop, runner.record.id, None)

    def get_session(self, session_id: str) -> SessionRecord | None:
        runner = self.runners.get(session_id)
        return runner.record if runner else self.store.get_session(session_id)

    def followed(self, session_id: str) -> list[SessionRecord]:
        """A finished session and the ones it followed (`continues` in the metadata), oldest first."""
        out: list[SessionRecord] = []
        next_id: str | None = session_id
        while next_id and len(out) < CONTEXT_TURNS and (rec := self.get_session(next_id)):
            out.insert(0, rec)
            next_id = rec.metadata.get("continues")
        return out

    def list_sessions(self, **filters: Any) -> list[SessionRecord]:
        return self.store.list_sessions(**filters)

    def events(self, session_id: str, after_seq: int = -1) -> list[Event]:
        return self.store.get_events(session_id, after_seq=after_seq)

    def _active(self, session_id: str) -> SessionRunner:
        runner = self.runners.get(session_id)
        if not runner or runner.done.is_set():
            raise ValueError("session is not active")
        return runner

    async def control(self, session_id: str, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._active(session_id).control(command, payload)

    async def manual_action(self, session_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._active(session_id).manual_action(payload)

    async def operator_input(self, session_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._active(session_id).operator_input(payload)

    async def wait(self, session_id: str, timeout: float | None = None) -> SessionRecord:
        runner = self.runners.get(session_id)
        if runner:
            await asyncio.wait_for(runner.done.wait(), timeout=timeout)
            return runner.record
        rec = self.store.get_session(session_id)
        if not rec:
            raise KeyError(session_id)
        return rec

    async def shutdown(self) -> None:
        await self.schedules.close()
        await self.flows.close()  # first: stopping a flow also cancels the sessions it started
        for runner in list(self.runners.values()):
            if not runner.done.is_set():
                runner.controller.cancel()
                if runner.task:
                    runner.task.cancel()
        for runner in list(self.runners.values()):
            if runner.task:
                try:
                    await asyncio.wait_for(runner.done.wait(), timeout=15)
                except TimeoutError:
                    pass
        await self.chat.close()
        await self.catalog.close()
        self.store.close()

