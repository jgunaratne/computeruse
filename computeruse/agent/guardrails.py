"""Guardrails: policy checks applied to every proposed action before execution.

A rule returns ALLOW, BLOCK (the model receives an error tool_result and must
choose another approach) or REQUIRE_APPROVAL (the session pauses until a human
approves/rejects in the UI). Rules are pure functions of the action + context,
so they are trivially unit-testable and every decision is logged as telemetry.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol
from urllib.parse import urlparse

from computeruse.computer.actions import (
    Action,
    Click,
    Drag,
    KeyPress,
    MouseDown,
    MouseMove,
    MouseUp,
    TypeText,
)


class Decision(str, Enum):
    ALLOW = "allow"
    BLOCK = "block"
    REQUIRE_APPROVAL = "require_approval"


LEVELS = {"allow": Decision.ALLOW, "ask": Decision.REQUIRE_APPROVAL, "deny": Decision.BLOCK}  # a permission's levels


@dataclass
class GuardrailResult:
    decision: Decision
    rule: str | None = None
    reason: str | None = None

    @classmethod
    def allow(cls) -> GuardrailResult:
        return cls(Decision.ALLOW)


@dataclass
class GuardrailContext:
    backend: str
    task: str
    step: int
    isolated: bool = True
    recent_actions: list[str] = field(default_factory=list)


class Guardrail(Protocol):
    name: str

    def check(self, action: Action, ctx: GuardrailContext) -> GuardrailResult: ...


def _normalise_chord(chord: str) -> str:
    aliases = {"control": "ctrl", "cmd": "super", "command": "super", "win": "super", "meta": "super",
               "option": "alt", "return": "enter", "del": "delete", "esc": "escape"}
    parts = [p.strip().lower() for p in chord.split("+") if p.strip()]
    parts = [aliases.get(p, p) for p in parts]
    mods = sorted(p for p in parts[:-1])
    return "+".join(mods + parts[-1:])


_URL_RE = re.compile(r"(?:(?:https?://)|(?:www\.))?([a-z0-9-]+(?:\.[a-z0-9-]+)+)(?:[/:?#]|$)", re.I)


def extract_domains(text: str) -> list[str]:
    """Domains a `type` action is likely navigating to (URL-ish tokens)."""
    found: list[str] = []
    for token in re.split(r"\s+", text.strip()):
        if not token:
            continue
        if "://" in token or token.lower().startswith("www.") or ("." in token and "/" in token):
            parsed = urlparse(token if "://" in token else f"http://{token}")
            if parsed.hostname:
                found.append(parsed.hostname.lower())
                continue
        m = _URL_RE.match(token)
        if m and ("://" in token or token.lower().startswith("www.")):
            found.append(m.group(1).lower())
    # Bare "example.com\n" style navigation also counts.
    stripped = text.strip()
    if "\n" in text and " " not in stripped and "." in stripped and not found:
        parsed = urlparse(f"http://{stripped.splitlines()[0]}")
        if parsed.hostname and re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", parsed.hostname, re.I):
            found.append(parsed.hostname.lower())
    return found


def _domain_matches(host: str, pattern: str) -> bool:
    pattern = pattern.lower().lstrip("*.")
    return host == pattern or host.endswith("." + pattern)


class BlockedKeys:
    """Block key chords that could lock, kill or break out of the session."""

    name = "blocked_keys"

    def __init__(self, chords: list[str], only_when_not_isolated: bool = False) -> None:
        self.chords = {_normalise_chord(c) for c in chords}
        self.only_when_not_isolated = only_when_not_isolated

    def check(self, action: Action, ctx: GuardrailContext) -> GuardrailResult:
        if not isinstance(action, KeyPress):
            return GuardrailResult.allow()
        if self.only_when_not_isolated and ctx.isolated:
            return GuardrailResult.allow()
        if _normalise_chord(action.text) in self.chords:
            return GuardrailResult(Decision.BLOCK, self.name, f"key chord {action.text!r} is not permitted")
        return GuardrailResult.allow()


class DomainPolicy:
    """Allow/block navigation by typed URL (browser-control surface)."""

    name = "domain_policy"

    def __init__(self, allowed: list[str] | None = None, blocked: list[str] | None = None) -> None:
        self.allowed = allowed or []
        self.blocked = blocked or []

    def check(self, action: Action, ctx: GuardrailContext) -> GuardrailResult:
        if not isinstance(action, TypeText):
            return GuardrailResult.allow()
        for host in extract_domains(action.text):
            if any(_domain_matches(host, b) for b in self.blocked):
                return GuardrailResult(Decision.BLOCK, self.name, f"domain {host} is blocked by policy")
            if self.allowed and not any(_domain_matches(host, a) for a in self.allowed):
                return GuardrailResult(Decision.BLOCK, self.name,
                                       f"domain {host} is not in the allowlist ({', '.join(self.allowed)})")
        return GuardrailResult.allow()


_SECRET_PATTERNS = [
    (re.compile(r"\b(?:\d[ -]*?){13,19}\b"), "looks like a payment card number"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "looks like a US SSN"),
    (re.compile(r"(?i)\b(?:sk|pk|api|token|secret|password|passwd|pwd)[-_ ]?(?:key|live|test)?[-_ ]?[:=]\s*\S{6,}"),
     "looks like a credential"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "looks like an API key"),
]
_DESTRUCTIVE_PATTERNS = [
    (re.compile(r"(?i)(^|[;&|]\s*)(sudo\s+)?rm\s+-[a-z]*r[a-z]*f?\s"), "recursive delete"),
    (re.compile(r"(?i)(^|[;&|]\s*)(sudo\s+)?(mkfs|dd\s+if=|shutdown|reboot|poweroff|halt)\b"), "destructive system command"),
    (re.compile(r"(?i)(^|[;&|]\s*)git\s+push\s+.*--force"), "force push"),
    (re.compile(r"(?i)(^|[;&|]\s*)(drop\s+(table|database)|truncate\s+table)\b"), "destructive SQL"),
    (re.compile(r"(?i)(^|[;&|]\s*)(sudo|su)\s"), "privilege escalation"),
]


def strictest(results: list[GuardrailResult]) -> GuardrailResult:
    """The first result that blocks, else the first that asks, else allow."""
    for decision in (Decision.BLOCK, Decision.REQUIRE_APPROVAL):
        if hit := next((r for r in results if r.decision == decision), None):
            return hit
    return GuardrailResult.allow()


class SensitiveText:
    """Secrets and destructive commands in typed text: human approval, unless the permissions say otherwise."""

    name = "sensitive_text"

    def __init__(self, max_length: int = 4000, commands: bool = True, *, secrets: str = "ask",
                 destructive: str = "ask") -> None:
        self.max_length = max_length
        self.secrets, self.destructive = LEVELS[secrets], LEVELS[destructive]
        self.commands = commands  # off for terminals, where TerminalCommands judges the whole line

    def check(self, action: Action, ctx: GuardrailContext) -> GuardrailResult:
        if not isinstance(action, TypeText):
            return GuardrailResult.allow()
        if len(action.text) > self.max_length:
            return GuardrailResult(Decision.BLOCK, self.name,
                                   f"type action of {len(action.text)} chars exceeds limit {self.max_length}")
        found = [GuardrailResult(self.destructive, self.name, f"typed text contains a {why}")
                 for pattern, why in _DESTRUCTIVE_PATTERNS if self.commands and pattern.search(action.text)]
        found += [GuardrailResult(self.secrets, self.name, f"typed text {why}")
                  for pattern, why in _SECRET_PATTERNS if pattern.search(action.text)]
        return strictest(found)


_RISKY_COMMANDS = [(re.compile(p, re.I), why) for p, why in (
    (r"\brm\s+(?:\S+\s+)*-\w*[rf]|\brm\s+.*--(?:recursive|force)|\bfind\b.*\s-delete\b", "deletes files without asking"),
    (r"\b(?:mkfs\S*|wipefs|fdisk|sfdisk|sgdisk|parted|shred|dd)\b|>\s*/dev/(?:sd|nvme|vd|disk)", "writes to a disk directly"),
    (r"\b(?:shutdown|reboot|poweroff|halt)\b|\binit\s+[06]\b", "restarts or turns off the machine"),
    (r"\bsystemctl\s+(?:\S+\s+)*(?:stop|disable|mask|restart|kill|isolate)\b", "stops or restarts a service"),
    (r"\b(?:qm|pct)\s+(?!list|status|config|help|pending|listsnapshot|agent\s+\d+\s+ping)\w", "changes a virtual machine or container"),
    (r"\bpvesh\s+(?:delete|set|create)\b|\bpvecm\s+(?!status|nodes|help)\w|\bpveum\s+\w+\s+(?!list)", "changes the Proxmox cluster"),
    (r"\b(?:zpool|zfs)\s+(?!list|status|get|iostat|history|version)\w|\b(?:lv|vg|pv)(?:remove|reduce|create|extend|resize)\b",
     "changes storage pools or volumes"),
    (r"\b(?:apt|apt-get|dnf|yum|brew|pacman|snap)\s+(?:\S+\s+)*(?:remove|purge|autoremove|uninstall|erase|-R\w*)\b", "removes software"),
    (r"\b(?:sudo|su|doas)\b", "runs with root"),
    (r"\|\s*(?:\S*/)?(?:ba|z|da|k)?sh\b", "runs a downloaded or generated script"),
    (r"\b(?:chmod|chown|chgrp)\s+(?:\S+\s+)*-\w*R", "changes permissions on many files"),
    (r"\b(?:iptables|nft|ufw|pfctl)\b", "changes the firewall"),
    (r"\bgit\s+push\b.*(?:--force|\s-f\b)", "force-pushes"), (r"\b(?:drop\s+(?:table|database)|truncate\s+table)\b", "deletes data"),
)]
_RUN_KEYS = {"return", "enter", "kp_enter", "ctrl+j", "ctrl+m", "ctrl+o"}


class TerminalCommands:
    """Approval at the moment a shell command would run, judged on the line that is actually on screen.

    Looking at the screen rather than at what was typed also covers history recall, completion and
    commands typed in pieces. It is a safety net against mistakes, not a sandbox.
    """

    name = "terminal_command"

    def __init__(self, current_line: Callable[[], str], ask_always: bool = False, *, commands: str = "allow",
                 destructive: str = "ask") -> None:
        self.current_line = current_line
        self.commands = LEVELS["ask" if ask_always and commands == "allow" else commands]  # the machine may only tighten
        self.destructive = LEVELS[destructive]

    def check(self, action: Action, ctx: GuardrailContext) -> GuardrailResult:
        if isinstance(action, KeyPress) and _normalise_chord(action.text) in _RUN_KEYS:
            commands = [self.current_line()]
        elif isinstance(action, TypeText) and "\n" in action.text:
            *typed, _ = action.text.split("\n")
            commands = [self.current_line() + typed[0], *typed[1:]]
        else:
            return GuardrailResult.allow()
        shown = "; ".join(c.strip() for c in commands if c.strip())
        if not shown:
            return GuardrailResult.allow()
        found = [GuardrailResult(self.destructive, self.name, f"this {why}: {shown}")
                 for pattern, why in _RISKY_COMMANDS if any(pattern.search(c) for c in commands)]
        why = "commands are set to Never allow" if self.commands == Decision.BLOCK else "every command here needs approval"
        return strictest([*found, GuardrailResult(self.commands, self.name, f"{why}: {shown}")])


class OperationPermissionRule:
    """Enforce granular per-operation tool permissions (allow / ask / deny)."""

    name = "operation_permission"

    def __init__(self, permissions: dict[str, str] | None = None) -> None:
        self.permissions = dict(permissions or {})

    def _verdict(self, key: str, label: str) -> GuardrailResult:
        lvl = self.permissions.get(key, "allow")
        if lvl == "deny":
            return GuardrailResult(Decision.BLOCK, self.name, f"{label} ({key}) is set to Never allow")
        if lvl == "ask":
            return GuardrailResult(Decision.REQUIRE_APPROVAL, self.name, f"{label} ({key}) requires approval")
        return GuardrailResult.allow()

    def check(self, action: Action, ctx: GuardrailContext) -> GuardrailResult:
        if isinstance(action, (Click, MouseMove, MouseDown, MouseUp)):
            return self._verdict("input::pointer_click", "Pointer click")
        if isinstance(action, Drag):
            return self._verdict("input::pointer_drag", "Click and drag")
        if isinstance(action, KeyPress):
            if "+" in action.text or action.text.lower() in ("escape", "return", "enter"):
                res = self._verdict("input::keyboard_shortcuts", f"Key chord {action.text!r}")
                if res.decision != Decision.ALLOW:
                    return res
            return GuardrailResult.allow()
        if isinstance(action, TypeText):
            if extract_domains(action.text):
                res = self._verdict("browser::navigate_url", "URL navigation")
                if res.decision != Decision.ALLOW:
                    return res
            if ctx.backend == "browser":
                res = self._verdict("browser::fill_forms", "Form input")
                if res.decision != Decision.ALLOW:
                    return res
            return self._verdict("input::keyboard_type", "Typing text")
        return GuardrailResult.allow()


class GuardrailPolicy:
    """Ordered rule set. BLOCK wins over REQUIRE_APPROVAL wins over ALLOW."""

    def __init__(self, rules: list[Guardrail] | None = None) -> None:
        self.rules: list[Guardrail] = rules or []

    def evaluate(self, action: Action, ctx: GuardrailContext) -> GuardrailResult:
        verdict = GuardrailResult.allow()
        for rule in self.rules:
            result = rule.check(action, ctx)
            if result.decision == Decision.BLOCK:
                return result
            if result.decision == Decision.REQUIRE_APPROVAL and verdict.decision == Decision.ALLOW:
                verdict = result
        return verdict

    @classmethod
    def default(cls, *, blocked_keys: list[str], desktop_blocked_keys: list[str],
                allowed_domains: list[str], blocked_domains: list[str], max_type_length: int,
                operation_permissions: dict[str, str] | None = None,
                terminal: TerminalCommands | None = None) -> GuardrailPolicy:
        levels = operation_permissions or {}
        rules: list[Guardrail] = [
            BlockedKeys(blocked_keys),
            BlockedKeys(desktop_blocked_keys, only_when_not_isolated=True),
            DomainPolicy(allowed_domains, blocked_domains),
            SensitiveText(max_type_length, commands=terminal is None,
                          secrets=levels.get("system::sensitive_text", "ask"),
                          destructive=levels.get("system::destructive_actions", "ask")),
            *([terminal] if terminal else []),
        ]
        if operation_permissions:
            rules.append(OperationPermissionRule(operation_permissions))
        return cls(rules)
