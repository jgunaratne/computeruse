"""The `computeruse` command. Each subcommand is a module here with `run()` and, if it takes any, `add_options()`.

Only the module of the command being run is imported, so `computeruse --help` or a daemon starting in a VM does not
wait for the server and the model clients to load.
"""

from __future__ import annotations

import argparse
import importlib
import logging
import os
import sys

from computeruse import __version__

COMMANDS = {  # name: (module, help). The daemon is a program of its own; see main().
    "serve": ("serve", "run the API + web UI server"),
    "run": ("run", "run a single task headlessly and stream the trace"),
    "eval": ("evaluate", "run an eval suite"),
    "readout": ("readout", "print the product metrics readout"),
    "pair": ("pair", "show a QR code that connects the iPhone app to this server"),
    "ask": ("ask", "give the running server a task and print what happens"),
    "doctor": ("doctor", "check the environment"),
    "models": ("models", "list the models the configured credentials can call (live-verified)"),
    "daemon": (None, "run the in-VM control daemon (args passed through)"),
}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command, rest = split_command(argv)
    if command == "daemon":  # its options are its own, so argparse here must not see them
        from computeruse.computer.daemon import main as daemon_main

        return daemon_main(rest) or 0
    args = build_parser(command).parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not args.verbose:
        logging.getLogger("httpx").setLevel(logging.WARNING)
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    try:
        return int(args.run(args) or 0)
    except KeyboardInterrupt:
        return 130


def build_parser(command: str | None = None) -> argparse.ArgumentParser:
    """The parser, with the options of `command` filled in."""
    p = argparse.ArgumentParser(prog="computeruse", description="Computer-use agent harness", allow_abbrev=False)
    p.add_argument("--version", action="version", version=f"computeruse {__version__}")
    p.add_argument("--data-dir", help="override COMPUTERUSE_DATA_DIR")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, (module_name, summary) in COMMANDS.items():
        parser = sub.add_parser(name, help=summary)
        if name == command:
            module = importlib.import_module(f"computeruse.cli.{module_name}")
            if hasattr(module, "add_options"):
                module.add_options(parser)
            parser.set_defaults(run=module.run)
    return p


def split_command(argv: list[str]) -> tuple[str | None, list[str]]:
    """The subcommand and what follows it, skipping the options that come before it."""
    i = 0
    while i < len(argv):
        if argv[i] in ("-v", "--verbose") or argv[i].startswith("--data-dir="):
            i += 1
        elif argv[i] == "--data-dir":
            i += 2
        else:
            return (argv[i], argv[i + 1:]) if argv[i] in COMMANDS else (None, [])
    return None, []
