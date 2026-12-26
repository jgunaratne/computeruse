"""The user's own machines, listed in `machines.toml` (see machines.example.toml).

Each entry becomes a computer the agent can drive, with an id of the form `<kind>:<name>`:

    mac:mini          a Mac, through the ghost-mac agent
    vm:home/101       a Proxmox VM, through its console (every VM the token can see is listed)
    terminal:pve1     a shell on any machine, over SSH, or through an agentd node

Android phones need no entry: `android:<serial>` appears when adb sees one (see android.py).
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REAL_MACHINES = ("desktop", "mac", "vm", "android")  # one screen, one pointer: one session at a time
REQUIRED = {"mac": ("url", "token"), "proxmox": ("url", "token_id", "token_secret"), "terminal": ("ssh",),
            "agentd": ("url", "token")}
OPTIONAL = {"mac": ("name",), "proxmox": ("name", "ca_file", "verify_tls"), "terminal": ("name", "approve"),
            "agentd": ("name", "approve", "node", "cwd")}


def backend_kind(backend: str) -> str:
    """"vm:home/101" → "vm"; the built-in computers are their own kind."""
    return backend.split(":", 1)[0]


class MachinesError(ValueError):
    """machines.toml cannot be used as written."""


@dataclass(frozen=True)
class Machine:
    kind: str  # mac | proxmox | terminal | agentd
    key: str
    options: dict[str, Any] = field(repr=False)  # holds tokens

    @property
    def name(self) -> str:
        return str(self.options.get("name") or self.key)


def load_machines(path: Path) -> list[Machine]:
    if not path.is_file():
        return []
    try:
        data = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as e:
        raise MachinesError(f"{path} is not valid TOML: {e}") from e
    machines: list[Machine] = []
    for kind, entries in data.items():
        if kind not in REQUIRED:
            raise MachinesError(f"{path}: unknown section [{kind}.…]; use {', '.join(REQUIRED)}")
        if not isinstance(entries, dict) or not all(isinstance(v, dict) for v in entries.values()):
            raise MachinesError(f"{path}: give each machine a name, e.g. [{kind}.mini]")
        for key, options in entries.items():
            if missing := [k for k in REQUIRED[kind] if not options.get(k)]:
                raise MachinesError(f"{path}: [{kind}.{key}] needs {', '.join(missing)}")
            if unknown := set(options) - {*REQUIRED[kind], *OPTIONAL[kind]}:
                raise MachinesError(f"{path}: [{kind}.{key}] has unknown settings: {', '.join(sorted(unknown))}")
            if options.get("approve") not in (None, "risky", "all"):
                raise MachinesError(f'{path}: [{kind}.{key}] approve must be "risky" or "all"')
            if kind == "terminal" and str(options["ssh"]).startswith("-"):
                raise MachinesError(f"{path}: [{kind}.{key}] ssh must be a host, not an option")
            machines.append(Machine(kind, key, options))
    shells = [m.key for m in machines if m.kind in ("terminal", "agentd")]
    if twice := {k for k in shells if shells.count(k) > 1}:
        raise MachinesError(f"{path}: [terminal.…] and [agentd.…] share the name {', '.join(sorted(twice))}")
    return machines
