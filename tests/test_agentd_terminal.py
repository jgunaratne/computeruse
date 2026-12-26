"""The terminal that runs commands as agentd tasks. Checked by hand against a real node; this keeps it that way."""

from __future__ import annotations

import json
import re

import httpx
import pytest

from computeruse.computer.actions import parse_action
from computeruse.computer.agentd import AgentdTerminal
from computeruse.computer.base import ComputerError


def node(request: httpx.Request) -> httpx.Response:
    if request.headers["authorization"] != "Bearer good":
        return httpx.Response(401, json={"error": {"code": "unauthorized", "message": "Missing or invalid token."}})
    if request.url.path == "/v1/info":
        return httpx.Response(200, json={"name": "pi"})
    if request.method == "GET":
        return httpx.Response(200, json={"tasks": []})
    command = json.loads(request.content)["command"]
    mark = re.search(r"__cu_\w+?__", command).group()
    out = "/home/pi\n" if "pwd" in command else ""
    where = "/srv" if "cd /srv" in command else "/home/pi"
    return httpx.Response(200, json={"id": "1", "state": "exited", "exitCode": 0, "stdout": f"{out}\n{mark}{where}\n", "stderr": "",
                                     "nextStdoutOffset": 1, "nextStderrOffset": 0})


async def test_commands_run_where_the_last_one_ended():
    t = AgentdTerminal("https://pi.example", "good", transport=httpx.MockTransport(node))
    await t.start()

    async def run(command: str) -> str:
        await t.execute(parse_action({"action": "type", "text": command}))
        assert t.current_line() == command  # what the approval rules judge
        return (await t.execute(parse_action({"action": "key", "text": "Return"}))).output

    assert "/home/pi" in await run("pwd")
    screen = await run("cd /srv")
    assert "pi:/srv$" in screen and "__cu_" not in screen
    await t.stop()


async def test_a_bad_token_is_explained():
    with pytest.raises(ComputerError, match="invalid token"):
        await AgentdTerminal("https://pi.example", "bad", transport=httpx.MockTransport(node)).start()
