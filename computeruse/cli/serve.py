"""`computeruse serve`: the API and the web console."""

from __future__ import annotations

import argparse

import uvicorn

from computeruse.cli.settings import settings_from
from computeruse.server.access import is_loopback, load_or_create_token
from computeruse.server.app import create_app


def add_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--host")
    p.add_argument("--port", type=int)
    p.add_argument("--quiet", action="store_true")


def run(args: argparse.Namespace) -> int:
    s = settings_from(args)
    host, port = args.host or s.host, args.port or s.port
    s.host, s.port = host, port
    if not s.access_token and not is_loopback(host):
        # Reachable from other machines: never without a token (the API drives real computers).
        s.access_token = load_or_create_token(s.data_dir)
    uvicorn.run(create_app(s), host=host, port=port, log_level="info" if not args.quiet else "warning",
                ws_ping_interval=20, ws_ping_timeout=20,
                # uvloop forks to start a process, which can deadlock the server while live video is being decoded.
                loop="asyncio")
    return 0
