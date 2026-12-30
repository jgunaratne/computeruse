"""`computeruse models`: which models the configured credentials can call."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from computeruse.agent.aim import test_aim
from computeruse.agent.model import ModelError
from computeruse.agent.providers import ModelCatalog
from computeruse.cli.settings import settings_from


def add_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-probe", action="store_true", help="trust the provider catalogues; skip the 1-token probes")
    p.add_argument("--offline", action="store_true", help="no network: show the suggested ids only")
    p.add_argument("--test", metavar="MODEL", help="show MODEL a picture of a button and see whether it clicks it (one request)")


async def _test(catalog: ModelCatalog, model: str) -> int:
    ok, reason = catalog.check(model)
    if not ok:
        print(f"✗ {reason}", file=sys.stderr)
        return 1
    client = catalog.make(model)
    print(f"asking {client.name} to click a button in a test picture (loading a local model can take minutes) …", file=sys.stderr)
    try:
        result = await test_aim(client)
    except ModelError as e:
        print(f"✗ {e}")
        return 1
    finally:
        if close := getattr(client, "aclose", None):
            await close()
    print(f"{'✓' if result.ok else '✗'} {result.message} ({result.seconds:.1f} s)")
    if describe := getattr(client, "describe", None):
        print("  " + ", ".join(f"{k}: {v}" for k, v in describe().items() if v is not None))
    return 0 if result.ok else 1


async def _models(args: argparse.Namespace) -> int:
    s = settings_from(args)
    if args.offline:
        s.model_discovery = "off"
    elif args.no_probe:
        s.model_discovery = "list"
    catalog = ModelCatalog(s)
    catalog.refresh()
    if args.test:
        return await _test(catalog, args.test)
    if s.model_discovery != "off" and catalog.any_available():
        print(f"discovering models ({s.model_discovery}) for projects {catalog.projects or '-'} …", file=sys.stderr)
        await catalog.discover(force=True)
    models = catalog.models()
    state = catalog.discovery_state()
    if args.json:
        print(json.dumps({"models": [m.__dict__ for m in models], "default": catalog.default_model(),
                          "discovery": state, "providers": {p: st.__dict__ for p, st in catalog.status.items()}},
                         indent=2, default=str))
        return 0
    for provider, st in catalog.status.items():
        print(f" {'✓' if st.available else '✗'} {provider:10s} {st.reason}")
    if state["status"] == "done":
        print(f"   discovery: {state['count']} candidates, {state['verified']} verified usable, "
              f"{state['duration_ms']} ms" + (f", errors: {state['errors']}" if state["errors"] else ""))
    elif state["status"] == "error":
        print(f"   discovery failed: {state['errors']}")
    print()
    width = max([len(m.id) for m in models] + [5])
    print(f"   {'MODEL':{width}s}  {'PROVIDER':9s} {'TOOL':8s} {'PROJECT':16s} STATUS")
    for m in models:
        mark = "✓" if m.available and m.verified else "?" if m.available else "✗"
        print(f" {mark} {m.id:{width}s}  {m.provider:9s} {m.tool:8s} {(m.project or '-'):16s} {m.reason or 'available'}")
    default = catalog.default_model()
    print(f"\n default: {default or 'none available'}  (✓ verified by a live request · ? offered but unverified · ✗ unavailable)")
    return 0 if any(m.available for m in models) else 1


def run(args: argparse.Namespace) -> int:
    return asyncio.run(_models(args))
