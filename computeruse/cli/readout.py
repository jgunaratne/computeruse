"""`computeruse readout`: the product metrics."""

from __future__ import annotations

import argparse
import json

from computeruse.cli.settings import settings_from
from computeruse.telemetry import metrics
from computeruse.telemetry.store import Store


def add_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--since-days", type=float)
    p.add_argument("--backend")
    p.add_argument("--no-evals", action="store_true")
    p.add_argument("--json", action="store_true")


def run(args: argparse.Namespace) -> int:
    s = settings_from(args)
    store = Store(s.data_dir)
    try:
        summary = metrics.summarize(store, since_s=args.since_days * 86400 if args.since_days else None,
                                    backend=args.backend, include_evals=not args.no_evals)
        print(json.dumps(summary, indent=2, default=str) if args.json else metrics.readout_markdown(summary))
    finally:
        store.close()
    return 0
