"""`computeruse pair`: connect the iPhone app to this server."""

from __future__ import annotations

import argparse
import socket
import sys
from urllib.parse import urlencode

import httpx
import segno

from computeruse.cli.settings import settings_from
from computeruse.server.access import access_url, is_loopback, load_or_create_token


def add_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--address", help="host name or IP the phone should use (default: this machine's LAN address)")
    p.add_argument("--port", type=int)
    p.add_argument("--url", help="full public address when a TLS proxy or tunnel is in front")


def _lan_address() -> str:
    """The address other machines most likely reach this one at (no packet is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def run(args: argparse.Namespace) -> int:
    """Show the access link as a QR code for the iPhone app."""
    s = settings_from(args)
    token = s.access_token or load_or_create_token(s.data_dir)
    if args.url:
        base = args.url.rstrip("/")
        if "://" not in base:
            print("error: --url needs a scheme, e.g. https://computeruse.example.com", file=sys.stderr)
            return 2
        link = f"{base}/?{urlencode({'token': token})}"
    else:
        host = args.address or (s.host if s.host not in ("", "0.0.0.0", "::") and not is_loopback(s.host)
                                else _lan_address())
        link = access_url(host, args.port or s.port, token)
    segno.make(link, error="m").terminal(compact=True)
    print(f"\nScan this in the Computer Use app (Add a server), or paste the link:\n  {link}")
    print("Anyone with it can drive this server's computers. Delete <data dir>/access_token to revoke it.")
    try:
        ok = httpx.get(link.split("/?")[0] + "/api/health", timeout=3,
                       headers={"Authorization": f"Bearer {token}"}).status_code == 200
    except httpx.HTTPError:
        ok = False
    if not ok:
        print("\nNothing answers there with this token yet. Start the server so other machines can reach it:\n"
              "  computeruse serve --host 0.0.0.0", file=sys.stderr)
    return 0
