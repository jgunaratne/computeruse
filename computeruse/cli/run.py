"""`computeruse run`: one task without the web console, printed as it happens."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from computeruse.cli.settings import settings_from
from computeruse.evals.suite import find_suite, run_checker
from computeruse.server.orchestrator import Orchestrator


def add_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--task", "-t")
    p.add_argument("--backend", "-b", help="browser|desktop|simulated|remote|docker|x11, or a machine such as mac:mini")
    p.add_argument("--model", "-m", help="claude model id, 'scripted', or 'replay:<session_id>'")
    p.add_argument("--demo-task", help="<suite>/<task_id>: use a reference script (model=scripted)")
    p.add_argument("--max-steps", type=int)
    p.add_argument("--max-duration-s", type=float)
    p.add_argument("--max-cost-usd", type=float)
    p.add_argument("--auto-approve", action="store_true", help="never block on approvals (headless)")
    p.add_argument("--json", action="store_true", help="also print raw events as JSON lines")


def describe(e) -> str | None:
    d, t = e.data, e.type.value
    if t == "assistant.text":
        return f"  💬 {d.get('text', '').strip()}"
    if t == "action.proposed":
        return f"  → {d.get('description')}"
    if t == "action.executed":
        err = f"  ✗ {d.get('error')}" if not d.get("ok", True) else ""
        return f"    done in {d.get('duration_ms', 0):.0f} ms{err}"
    if t == "guardrail.decision" and d.get("decision") != "allow":
        return f"  🛡 {d.get('decision')}: {d.get('reason')}"
    if t == "approval.requested":
        return f"  ⏸ approval needed: {d.get('reason')} ({d.get('description')})"
    if t == "stuck.nudged":
        return "  ⚠ no screen change; nudging the model"
    if t == "model.retry":
        return f"  ↻ model retry: {d.get('error')}"
    if t == "error":
        return f"  ✗ {d.get('message') or d.get('detail')}"
    if t == "session.ended":
        return f"■ ended: {d.get('outcome')} — {d.get('reason') or ''} ({d.get('steps')} steps, {d.get('turns')} turns, " \
               f"{(d.get('duration_ms') or 0) / 1000:.1f}s, ${d.get('cost_usd') or 0:.3f})"
    if t == "turn.started" and d.get("phase") == "eval_check":
        return f"  ✓ checker passed: {d.get('detail')}" if d.get("passed") else f"  checker: {d.get('detail')}"
    return None


async def _run(args: argparse.Namespace) -> int:
    s = settings_from(args)
    orch = Orchestrator(s)
    try:
        task, script, backend, checker, tags = args.task or "", None, args.backend, None, ["cli"]
        if args.demo_task:
            suite_name, task_id = args.demo_task.split("/", 1)
            suite = find_suite(suite_name)
            spec = suite.task(task_id)
            task, script, backend = task or spec.instruction, spec.script, backend or suite.backend
            tags += ["demo", *spec.tags]

            async def checker(runner, result):  # type: ignore[no-redef]
                return await run_checker(spec.checker, runner, result)
        if not task:
            print("error: --task or --demo-task is required", file=sys.stderr)
            return 2
        overrides = {k: getattr(args, k) for k in ("max_steps", "max_duration_s", "max_cost_usd") if getattr(args, k) is not None}
        overrides["auto_approve"] = args.auto_approve
        q = orch.bus.subscribe(None)
        rec = await orch.create_session(task=task, backend=backend or "browser", model=args.model or s.model,
                                        overrides=overrides, script=script, tags=tags, checker=checker)
        print(f"▶ session {rec.id} on {rec.backend} with {rec.model}\n  task: {task}")

        async def printer() -> None:
            while True:
                e = await q.get()
                if e is None or e.session_id != rec.id:
                    continue
                line = describe(e)
                if line:
                    print(line, flush=True)
                if args.json:
                    print(json.dumps(e.to_wire()), flush=True)

        p = asyncio.create_task(printer())
        try:
            rec = await orch.wait(rec.id)
        finally:
            p.cancel()
        if rec.eval_passed is not None:
            print(f"  verifier: {'PASS' if rec.eval_passed else 'FAIL'} — {rec.eval_detail}")
        print(f"  frames + events: {s.data_dir / 'sessions' / rec.id}")
        return 0 if rec.success else 1
    finally:
        await orch.shutdown()


def run(args: argparse.Namespace) -> int:
    return asyncio.run(_run(args))
