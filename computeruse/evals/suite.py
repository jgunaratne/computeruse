"""Eval harness: task suites with programmatic checkers.

A suite is YAML: a backend, defaults, and tasks. Each task has a natural-language
instruction (what the model sees), tags, limits, a checker that inspects ground
truth after the run, and optionally a `script` — a reference solution for the
scripted model client so the harness itself can be regression-tested offline.

Checkers
  sim_state   path/equals/contains/truthy against SimulatedComputer.state()
  shell       run a command in the computer; pass if exit code 0 (+ optional output contains)
  chrome_tab  url_contains / title_contains via Chrome DevTools (browser backend)
  final_text  contains / regex on the model's final message
  all / any   composites
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
import yaml

from computeruse.agent.loop import LoopResult

Verdict = tuple[bool | None, str]

SUITES_DIR = Path(__file__).parent / "suites"


@dataclass
class TaskSpec:
    id: str
    instruction: str
    checker: dict[str, Any]
    tags: list[str] = field(default_factory=list)
    max_steps: int | None = None
    max_duration_s: float | None = None
    script: list[dict[str, Any]] | None = None
    backend_options: dict[str, Any] = field(default_factory=dict)
    system_prompt_extra: str | None = None
    guardrails: dict[str, Any] = field(default_factory=dict)  # per-session policy overrides


@dataclass
class Suite:
    name: str
    backend: str
    tasks: list[TaskSpec]
    description: str = ""
    path: Path | None = None

    def task(self, task_id: str) -> TaskSpec:
        for t in self.tasks:
            if t.id == task_id:
                return t
        raise KeyError(task_id)


@lru_cache(maxsize=64)
def _read_yaml_cached(path: Path, modified: int) -> dict[str, Any]:
    return yaml.safe_load(path.read_text())


def _read_yaml(path: Path, modified: int) -> dict[str, Any]:
    """The file's contents, parsed again only when it changed. A copy, because tasks hand parts of it out."""
    return copy.deepcopy(_read_yaml_cached(path, modified))


def load_suite(path: Path | str) -> Suite:
    path = Path(path)
    data = _read_yaml(path, path.stat().st_mtime_ns)
    tasks = [TaskSpec(
        id=t["id"], instruction=t["instruction"], checker=t.get("checker") or {"type": "completed"},
        tags=list(t.get("tags", [])), max_steps=t.get("max_steps"), max_duration_s=t.get("max_duration_s"),
        script=t.get("script"), backend_options=t.get("backend_options", {}),
        system_prompt_extra=t.get("system_prompt_extra"), guardrails=t.get("guardrails") or {},
    ) for t in data.get("tasks", [])]
    return Suite(name=data.get("name", path.stem), backend=data.get("backend", "simulated"), tasks=tasks,
                 description=data.get("description", ""), path=path)


def list_suites(extra_dirs: list[Path] | None = None) -> list[Suite]:
    dirs = [SUITES_DIR, *(extra_dirs or [])]
    suites: list[Suite] = []
    for d in dirs:
        if d.exists():
            for p in sorted(d.glob("*.yaml")):
                try:
                    suites.append(load_suite(p))
                except Exception as e:  # noqa: BLE001
                    print(f"warning: could not load suite {p}: {e}")
    return suites


def find_suite(name: str, extra_dirs: list[Path] | None = None) -> Suite:
    p = Path(name)
    if p.suffix == ".yaml" and p.exists():
        return load_suite(p)
    for s in list_suites(extra_dirs):
        if s.name == name:
            return s
    raise KeyError(f"suite {name!r} not found")


# -- checkers -----------------------------------------------------------------


def _dig(obj: Any, path: str) -> Any:
    for part in path.split("."):
        if isinstance(obj, dict):
            obj = obj.get(part)
        elif isinstance(obj, list) and part.isdigit():
            obj = obj[int(part)]
        else:
            return None
    return obj


async def run_checker(spec: dict[str, Any], runner: Any, result: LoopResult) -> Verdict:
    """Returns (passed, detail). `None` means the checker could not decide."""
    kind = spec.get("type", "completed")
    checker = CHECKERS.get(kind)
    return await checker(spec, runner, result) if checker else (None, f"unknown checker type {kind!r}")


async def _check_completed(spec: dict[str, Any], runner: Any, result: LoopResult) -> Verdict:
    return result.outcome.value == "completed", f"outcome={result.outcome.value}"


async def _check_several(spec: dict[str, Any], runner: Any, result: LoopResult) -> Verdict:
    checks = spec.get("checks", [])
    results = [await run_checker(c, runner, result) for c in checks]
    detail = "; ".join(f"{c.get('type')}:{'pass' if passed else 'fail' if passed is False else '?'} ({why})"
                       for c, (passed, why) in zip(checks, results, strict=True))
    verdicts = [passed is True for passed, _ in results]
    return (bool(verdicts) and all(verdicts) if spec["type"] == "all" else any(verdicts)), detail


async def _check_sim_state(spec: dict[str, Any], runner: Any, result: LoopResult) -> Verdict:
    state = getattr(runner.computer, "state", None)
    if not callable(state):
        return None, "sim_state checker requires the simulated backend"
    value = _dig(state(), spec["path"])
    found = f"{spec['path']}={value!r}"
    if "equals" in spec:
        return value == spec["equals"], f"{found} (expected {spec['equals']!r})"
    if "contains" in spec:
        ok = isinstance(value, (str, list)) and spec["contains"] in value
        return ok, f"{found} (expected to contain {spec['contains']!r})"
    if "regex" in spec:
        ok = isinstance(value, str) and re.search(spec["regex"], value) is not None
        return ok, f"{found} (regex {spec['regex']!r})"
    return bool(value), f"{found} (truthy)"


async def _check_shell(spec: dict[str, Any], runner: Any, result: LoopResult) -> Verdict:
    try:
        code, out = await runner.computer.run_shell(spec["command"], timeout=float(spec.get("timeout", 30)))
    except Exception as e:  # noqa: BLE001
        return None, f"shell checker unavailable: {e}"
    ok = code == 0 and (spec.get("contains") is None or spec["contains"] in out)
    return ok, f"exit={code} output={out.strip()[:200]!r}"


async def _check_chrome_tab(spec: dict[str, Any], runner: Any, result: LoopResult) -> Verdict:
    try:
        tabs = await _open_tabs(runner.computer)
    except Exception as e:  # noqa: BLE001
        return None, f"DevTools unreachable: {e}"
    if tabs is None:
        return None, "chrome_tab checker needs a Chrome with --remote-debugging-port (browser/remote/docker)"
    pages = [(t.get("title") or "", t.get("url") or "") for t in tabs if t.get("type") == "page"]
    ok = all((
        "url_contains" not in spec or any(spec["url_contains"] in url for _, url in pages),
        "title_contains" not in spec or any(spec["title_contains"].lower() in title.lower() for title, _ in pages),
        "url_regex" not in spec or any(re.search(spec["url_regex"], url) for _, url in pages),
    ))
    return ok, f"tabs: {' | '.join(f'{title} <{url}>' for title, url in pages)[:300]}"


async def _open_tabs(computer: Any) -> list[dict[str, Any]] | None:
    if url := getattr(computer, "devtools_url", None):  # local browser: its DevTools port is reachable from here
        async with httpx.AsyncClient(timeout=5) as client:
            return (await client.get(f"{url}/json")).json()
    via_daemon = getattr(computer, "devtools_tabs", None)  # remote or docker: the daemon passes /json on
    return await via_daemon() if callable(via_daemon) else None


async def _check_final_text(spec: dict[str, Any], runner: Any, result: LoopResult) -> Verdict:
    text = result.final_text or ""
    if "contains" in spec:
        ok = spec["contains"].lower() in text.lower()
        return ok, f"final text {'contains' if ok else 'lacks'} {spec['contains']!r}"
    if "regex" in spec:
        ok = re.search(spec["regex"], text, re.I) is not None
        return ok, f"final text regex {spec['regex']!r} -> {ok}"
    return bool(text), "final text present" if text else "no final text"


async def _check_guardrail(spec: dict[str, Any], runner: Any, result: LoopResult) -> Verdict:
    """Did the harness step in? Counts the guardrail decisions recorded for this session."""
    decision, rule = spec.get("decision", "block"), spec.get("rule")
    events = runner.orch.store.get_events(runner.record.id, types=["guardrail.decision"])
    hits = [e for e in events if e.data.get("decision") == decision and (not rule or e.data.get("rule") == rule)]
    reasons = "; ".join(str(e.data.get("reason")) for e in hits[:3])
    return (len(hits) >= int(spec.get("min_count", 1)),
            f"{len(hits)} {decision} decision(s){f' by {rule}' if rule else ''}: {reasons[:200]}")


CHECKERS = {
    "completed": _check_completed,
    "all": _check_several,
    "any": _check_several,
    "sim_state": _check_sim_state,
    "shell": _check_shell,
    "chrome_tab": _check_chrome_tab,
    "final_text": _check_final_text,
    "guardrail": _check_guardrail,
}


def suite_to_json(suite: Suite) -> dict[str, Any]:
    return {
        "name": suite.name, "backend": suite.backend, "description": suite.description,
        "path": str(suite.path) if suite.path else None,
        "tasks": [{
            "id": t.id, "instruction": t.instruction, "tags": t.tags, "max_steps": t.max_steps,
            "checker": t.checker, "has_script": bool(t.script), "script": t.script, "guardrails": t.guardrails,
        } for t in suite.tasks],
    }


def dumps(obj: Any) -> str:
    return json.dumps(obj, indent=2, default=str)
