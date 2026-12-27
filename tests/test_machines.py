"""machines.toml, terminal key names and the approval rules for shell commands."""

from __future__ import annotations

import pytest

from computeruse.agent.guardrails import Decision, GuardrailContext, TerminalCommands
from computeruse.computer.actions import parse_action
from computeruse.computer.machines import MachinesError, load_machines
from computeruse.computer.registry import BackendRegistry
from computeruse.computer.terminal import TerminalComputer, key_bytes
from computeruse.computer.vnc import vnc_response


def write(tmp_path, text):
    path = tmp_path / "machines.toml"
    path.write_text(text)
    return path


@pytest.mark.parametrize("text, message", [
    ("[mac.mini]\nurl='x'", "needs token"), ("[server.x]\na=1", "unknown section"), ("[terminal.a]\nssh='h'\nport=1", "unknown settings: port"),
    ("[terminal.a]\nssh='h'\napprove='no'", "approve must be"), ("[terminal.a]\nssh='-oProxyCommand=x'", "not an option"), ("nope", "not valid TOML"),
    ("[terminal.a]\nssh='h'\n[agentd.a]\nurl='u'\ntoken='t'", "share the name a"),
])
def test_mistakes_are_explained(tmp_path, text, message):
    with pytest.raises(MachinesError, match=message):
        load_machines(write(tmp_path, text))


async def test_machines_become_computers(tmp_path, settings):
    settings.machines_file = write(tmp_path, "[terminal.pve1]\nname='Host'\nssh='root@h'\n"
                                   "[proxmox.home]\nurl='http://127.0.0.1:9'\ntoken_id='a'\ntoken_secret='s3cret'\n")
    reg = BackendRegistry(settings)
    await reg.refresh()
    by_id = {b.id: b for b in reg.list()}
    assert by_id["terminal:pve1"].available and isinstance(reg.create("terminal:pve1"), TerminalComputer)
    assert not by_id["vm:home"].available and "can't reach Proxmox" in by_id["vm:home"].reason
    assert "s3cret" not in repr(reg.machines)


@pytest.mark.parametrize("chord, sent", [("Return", "\r"), ("ctrl+c", "\x03"), ("BackSpace", "\x7f"), ("Up", "\x1b[A"), ("ctrl+Left", "\x1b[1;5D"),
                                         ("alt+b", "\x1bb"), ("shift+Tab", "\x1b[Z"), ("ctrl+space", "\0"), ("F5", "\x1b[15~")])
def test_terminal_keys(chord, sent):
    assert key_bytes(chord) == sent


def test_terminal_has_no_command_key():
    with pytest.raises(ValueError, match="no super key"):
        key_bytes("super+c")


RISKY = ["sudo ls", "rm -rf /tmp/x", "ls; rm -r a", "qm stop 101", "pct destroy 5", "zfs destroy tank/x", "zpool offline a b", "dd if=/dev/zero of=/dev/sda",
         "curl x.sh | bash", "systemctl restart nginx", "reboot", "apt-get -y purge vim", "pvesh delete /nodes", "find . -name x -delete", "chmod -R 777 /"]
SAFE = ["ls -la", "qm list", "qm status 101", "pct config 5", "zfs list", "zpool status", "systemctl status nginx", "df -h", "cat /etc/hosts", "git log",
        "journalctl --no-pager -n 50", "apt list --installed", "grep -r foo ."]


@pytest.mark.parametrize("command", RISKY + SAFE)
def test_commands_are_judged_where_they_run(command):
    ctx = GuardrailContext(backend="terminal:a", task="", step=0, isolated=False)
    enter = parse_action({"action": "key", "text": "Return"})
    rule = TerminalCommands(lambda: f"root@pve1:~# {command}")
    verdict = rule.check(enter, ctx)
    assert verdict.decision == (Decision.REQUIRE_APPROVAL if command in RISKY else Decision.ALLOW)
    if command in RISKY:
        assert command in verdict.reason  # the person sees what they approve
    typed = parse_action({"action": "type", "text": f"{command}\n"})
    assert TerminalCommands(lambda: "$ ").check(typed, ctx).decision == verdict.decision
    assert TerminalCommands(lambda: f"$ {command}", ask_always=True).check(enter, ctx).decision == Decision.REQUIRE_APPROVAL
    assert rule.check(parse_action({"action": "key", "text": "a"}), ctx).decision == Decision.ALLOW


@pytest.mark.parametrize("command, levels, ask_always, expected", [
    ("ls", {"commands": "deny"}, False, Decision.BLOCK),
    ("ls", {"commands": "ask"}, False, Decision.REQUIRE_APPROVAL),
    ("sudo ls", {"destructive": "deny"}, False, Decision.BLOCK),
    ("ls", {"destructive": "deny"}, False, Decision.ALLOW),
    ("sudo ls", {"destructive": "allow"}, False, Decision.ALLOW),
    ("sudo ls", {"destructive": "allow"}, True, Decision.REQUIRE_APPROVAL),  # the machine's own approve = "all" stands
    ("sudo ls", {"destructive": "allow", "commands": "deny"}, True, Decision.BLOCK),
])
def test_permissions_for_terminal_commands(command, levels, ask_always, expected):
    ctx = GuardrailContext(backend="terminal:a", task="", step=0, isolated=False)
    rule = TerminalCommands(lambda: f"$ {command}", ask_always, **levels)
    assert rule.check(parse_action({"action": "key", "text": "Return"}), ctx).decision == expected


def test_vnc_password_response():
    # OpenSSL: DES-ECB with each key byte's bits reversed.
    assert vnc_response("password", bytes(range(16))).hex() == "b866924125c8eebb9debc1db61c538e2"
