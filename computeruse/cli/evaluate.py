"""`computeruse eval`: run a suite of tasks and check the results."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from computeruse.cli.settings import settings_from
from computeruse.evals.runner import report_markdown, run_suite
from computeruse.evals.suite import find_suite, list_suites
from computeruse.server.orchestrator import Orchestrator


def add_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--suite", "-s")
    p.add_argument("--list", action="store_true")
    p.add_argument("--model", "-m", default="scripted")
    p.add_argument("--backend", "-b")
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--task", action="append", help="only these task ids (repeatable)")
    p.add_argument("--concurrency", type=int, default=1)
    p.add_argument("--min-pass-rate", type=float, default=0.0, help="exit 1 below this rate (CI gate)")
    p.add_argument("--out", help="write the JSON summary here")


async def _eval(args: argparse.Namespace) -> int:
    if args.list:
        for suite in list_suites():
            print(f"{suite.name:24s} backend={suite.backend:10s} tasks={len(suite.tasks)}  {suite.description.strip()[:70]}")
        return 0
    if not args.suite:
        print("error: --suite is required (or --list)", file=sys.stderr)
        return 2
    s = settings_from(args)
    orch = Orchestrator(s)
    try:
        suite = find_suite(args.suite)

        def progress(rec):
            mark = "PASS" if rec.eval_passed else "FAIL" if rec.eval_passed is False else "----"
            print(f"  [{mark}] {rec.eval_task_id:36s} {rec.outcome.value if rec.outcome else '?':16s} "
                  f"steps={rec.steps:<3d} {str(rec.eval_detail or '')[:60]}", flush=True)

        print(f"▶ eval {suite.name} ({len(suite.tasks)} tasks × {args.repeats}) model={args.model} "
              f"backend={args.backend or suite.backend}")
        summary = await run_suite(orch, suite, model=args.model, repeats=args.repeats,
                                  task_ids=args.task, concurrency=args.concurrency, backend=args.backend,
                                  progress=progress)
        print()
        print(report_markdown(summary))
        if args.out:
            Path(args.out).write_text(json.dumps(summary, indent=2, default=str))
            print(f"\nwrote {args.out}")
        return 0 if (summary["pass_rate"] or 0) >= args.min_pass_rate else 1
    finally:
        await orch.shutdown()


def run(args: argparse.Namespace) -> int:
    return asyncio.run(_eval(args))
