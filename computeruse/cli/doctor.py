"""`computeruse doctor`: what this machine has, and what is missing."""

from __future__ import annotations

import argparse
import asyncio
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

from computeruse.agent.providers import ModelCatalog
from computeruse.cli.settings import settings_from
from computeruse.computer.profile import profile_age_label
from computeruse.computer.registry import BackendRegistry
from computeruse.computer.remote import find_chrome
from computeruse.computer.sso import security_key_forwarding
from computeruse.config import Settings


class Check(NamedTuple):
    name: str
    ok: bool | None  # None: worth knowing, neither good nor bad
    detail: str

    @property
    def mark(self) -> str:
        return "·" if self.ok is None else "✓" if self.ok else "✗"


def run(args: argparse.Namespace) -> int:
    s = settings_from(args)
    registry = BackendRegistry(s)
    asyncio.run(registry.refresh())
    print_checks(Check("python", True, sys.version.split()[0]), *_models(s), *_tools(s), *_backends(registry),
                 _browser_profile(registry), _security_keys(), *_files(s))
    return 0


def print_checks(*checks: Check) -> None:
    for check in checks:
        print(f" {check.mark} {check.name:22s} {check.detail}")


def _models(s: Settings) -> Iterator[Check]:
    catalog = ModelCatalog(s)
    for provider, status in catalog.refresh().items():
        yield Check(f"model:{provider}", status.available, status.reason)
    available = [f"{m.id} ({m.tool})" for m in catalog.models() if m.available]
    yield Check("models", bool(available), ", ".join(available) or "none — only model=scripted / replay will work")
    default = catalog.default_model()
    yield Check("default model", default is not None, default or f"{s.model} unavailable")
    if s.model_discovery == "off":
        yield Check("model discovery", None, "off (COMPUTERUSE_MODEL_DISCOVERY)")
    else:
        yield Check("model discovery", True, f"{s.model_discovery} — run `computeruse models` to list and verify "
                                             "what the credentials can call")


def _tools(s: Settings) -> Iterator[Check]:
    chrome = find_chrome(s.chrome_binary)
    yield Check("chrome", bool(chrome), chrome or "not found (set COMPUTERUSE_CHROME_BINARY)")
    xvfb, docker = shutil.which("Xvfb"), shutil.which("docker")
    yield Check("Xvfb", bool(xvfb), xvfb or "missing — browser/x11 backends need it")
    yield Check("docker", bool(docker), docker or "missing — docker backend unavailable")


def _backends(registry: BackendRegistry) -> Iterator[Check]:
    for b in registry.list():
        working = "ok" if b.isolated else "ok (NOT isolated: drives your real desktop)"
        yield Check(f"backend:{b.id}", b.available, b.reason or working)


def _browser_profile(registry: BackendRegistry) -> Check:
    profile = registry.browser_profile.status()
    if profile["mode"] == "ephemeral":
        return Check("browser profile", None, "ephemeral — cookies/logins are discarded after every session "
                                              "(COMPUTERUSE_CHROME_PROFILE_MODE)")
    if profile["in_use"]:
        state = "in use by a running session"
    elif profile["exists"]:
        state = f"{profile['size_mb']} MB, {profile_age_label(profile['last_used'])}"
    else:
        state = "not created yet — sign in once with Take control and it persists"
    return Check("browser profile", True, f"persistent at {profile['path']} ({state})")


def _security_keys() -> Check:
    keys = security_key_forwarding()
    if keys["available"]:
        return Check("security keys", True, f"forwarded via {keys['transport']} — {keys['detail']}")
    return Check("security keys", None, keys["detail"])


def _files(s: Settings) -> Iterator[Check]:
    web = Path(s.web_dist) / "index.html"
    yield Check("web ui build", web.exists(), str(web) if web.exists()
                else "not built: cd web && npm install && npm run build")
    yield Check("data dir", True, str(Path(s.data_dir).resolve()))
