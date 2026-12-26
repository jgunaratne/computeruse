"""The Mac backend against a fake ghost-mac agent that behaves like GhostMacAgent's HTTPServer.swift."""

from __future__ import annotations

import io
import json

import httpx
import pytest
from PIL import Image

from computeruse.agent.guardrails import Decision, GuardrailContext
from computeruse.agent.prompts import system_prompt
from computeruse.computer import ghostmac
from computeruse.computer.actions import parse_action
from computeruse.computer.base import ComputerError
from computeruse.computer.ghostmac import GhostMacComputer, mac_keys

ACTIONS = {"click", "double_click", "triple_click", "right_click", "drag", "type", "key", "scroll", "wake"}


class FakeAgent:
    def __init__(self, *, actions=ACTIONS, **health):
        self.inputs: list[dict] = []
        self.actions = actions
        self.health = {"hostname": "Mac mini", "state": "idle", "screenRecordingGranted": True,
                       "accessibilityGranted": True, "displayWidth": 2560, "displayHeight": 1440} | health

    def __call__(self, r: httpx.Request) -> httpx.Response:
        if r.headers.get("authorization") != "Bearer tok":
            return httpx.Response(401, json={"ok": False, "message": "Unauthorized"})
        if r.url.path == "/health":
            return httpx.Response(200, json=self.health)
        if r.url.path == "/screen":
            w = min(self.health["displayWidth"], int(r.url.params["width"]))
            buf = io.BytesIO()
            Image.new("RGB", (w, round(w * 9 / 16)), "navy").save(buf, "JPEG")
            return httpx.Response(200, content=buf.getvalue(), headers={"content-type": "image/jpeg"})
        body = json.loads(r.content)
        if body["action"] not in self.actions:
            return httpx.Response(400, json={"ok": False, "message": f"Unknown action: {body['action']}"})
        self.inputs.append(body)
        return httpx.Response(200, json={"ok": True, "message": "ok"})


def make(agent, token="tok"):
    return GhostMacComputer("http://mac:7821", token, transport=httpx.MockTransport(agent))


@pytest.fixture
async def mac():
    agent = FakeAgent()
    comp = make(agent)
    await comp.start()
    agent.inputs.clear()

    async def do(**payload):
        return await comp.execute(parse_action(payload))

    yield comp, agent, do
    await comp.stop()


async def test_start_wakes_the_mac_and_sizes_the_display():
    agent = FakeAgent()
    comp = make(agent)
    await comp.start()
    assert agent.inputs == [{"action": "wake"}]
    assert comp.display.size == (1920, 1080)  # 2560 wide, captured at 1920
    frame = await comp.screenshot()
    assert frame.png.startswith(b"\x89PNG") and (await comp.preview_jpeg()).startswith(b"\xff\xd8")


@pytest.mark.parametrize("health, token, message", [
    ({"accessibilityGranted": False}, "tok", "needs Accessibility permission"),
    ({"state": "running"}, "tok", "running a task of its own"),
    ({"state": "awaitingApproval"}, "tok", "running a task of its own"),
    ({}, "wrong", "ghostmac-token"),
])
async def test_start_explains_what_is_wrong(health, token, message):
    with pytest.raises(ComputerError, match=message):
        await make(FakeAgent(**health), token).start()


async def test_unreachable_mac_is_reported():
    def refuse(_):
        raise httpx.ConnectError("refused")
    h = await make(refuse).health()
    assert not h.ok and "awake" in h.detail


async def test_positions_are_relative_and_bounds_checked(mac):
    _, agent, do = mac
    assert (await do(action="right_click", coordinate=[960, 540])).ok
    assert agent.inputs[-1] == {"action": "right_click", "x": pytest.approx(500, abs=0.3), "y": pytest.approx(500, abs=0.5)}
    assert not (await do(action="left_click", coordinate=[1920, 10])).ok
    assert len(agent.inputs) == 1


async def test_two_quick_clicks_become_a_double_click(mac, monkeypatch):
    _, agent, do = mac
    now = [100.0]
    monkeypatch.setattr(ghostmac.time, "monotonic", lambda: now[0])
    for wait in (0, 0.2, 0.2, 5):
        now[0] += wait
        await do(action="left_click", coordinate=[10, 10])
    assert [i["action"] for i in agent.inputs] == ["click", "double_click", "click", "click"]


async def test_press_move_release_is_one_drag(mac):
    _, agent, do = mac
    for step in ({"action": "left_mouse_down", "coordinate": [100, 100]}, {"action": "mouse_move", "coordinate": [200, 150]},
                 {"action": "left_mouse_up", "coordinate": [300, 200]}):
        assert (await do(**step)).ok
    assert [i["action"] for i in agent.inputs] == ["drag"]
    assert agent.inputs[0]["toX"] > agent.inputs[0]["x"]
    # Without movement it is a click, and a stray release does nothing.
    await do(action="left_mouse_down", coordinate=[5, 5])
    await do(action="left_mouse_up", coordinate=[6, 5])
    await do(action="left_mouse_up")
    assert [i["action"] for i in agent.inputs] == ["drag", "click"]


async def test_an_older_agent_says_so_for_drags():
    agent = FakeAgent(actions=ACTIONS - {"drag", "triple_click"})
    comp = make(agent)
    await comp.start()
    r = await comp.execute(parse_action({"action": "left_click_drag", "start_coordinate": [1, 1], "coordinate": [90, 90]}))
    assert not r.ok and "too old for drag" in r.error


async def test_text_scroll_and_unsupported(mac):
    _, agent, do = mac
    await do(action="type", text="héllo\nyou\t")
    assert agent.inputs == [{"action": "type", "text": "héllo"}, {"action": "key", "keys": ["return"]},
                            {"action": "type", "text": "you"}, {"action": "key", "keys": ["tab"]}]
    await do(action="scroll", coordinate=[10, 10], scroll_direction="down", scroll_amount=2)
    assert (agent.inputs[-1]["deltaX"], agent.inputs[-1]["deltaY"]) == (0, -6)
    await do(action="mouse_move", coordinate=[10, 10])
    assert (agent.inputs[-1]["action"], agent.inputs[-1]["deltaY"]) == ("scroll", 0)
    for bad in ({"action": "middle_click", "coordinate": [1, 1]}, {"action": "left_click", "coordinate": [1, 1], "text": "super"},
                {"action": "hold_key", "text": "a", "duration": 1}):
        assert "not supported on the Mac" in (await do(**bad)).error


@pytest.mark.parametrize("chord, keys", [
    ("super+l", ["cmd", "l"]), ("cmd+shift+T", ["cmd", "shift", "t"]), ("Return", ["return"]), ("BackSpace", ["backspace"]),
    ("Delete", ["forwarddelete"]), ("Page_Down", ["pagedown"]), ("ctrl+plus", ["ctrl", "shift", "="]), ("?", ["shift", "/"]),
    ("A", ["shift", "a"]), ("super+bracketleft", ["cmd", "["]), ("super+space", ["cmd", "space"]), ("alt+Left", ["alt", "left"]),
    ("super++", ["cmd", "shift", "="]), ("F5", ["f5"]),
])
def test_key_names(chord, keys):
    assert mac_keys(chord) == keys


async def test_mac_guardrails_allow_the_address_bar_but_not_logging_out(settings):
    from computeruse.server.orchestrator import Orchestrator
    policy = Orchestrator(settings).make_policy(None, "mac:mini")
    ctx = GuardrailContext(backend="mac:mini", task="", step=0, isolated=False)

    def decide(chord):
        return policy.evaluate(parse_action({"action": "key", "text": chord}), ctx).decision

    assert decide("cmd+l") == Decision.ALLOW
    assert decide("cmd+shift+q") == Decision.BLOCK
    assert decide("ctrl+cmd+q") == Decision.BLOCK


def test_prompt_uses_mac_shortcuts():
    text = system_prompt("mac:mini", (1440, 810))
    assert "cmd+l" in text and "ctrl+l" not in text
    assert "ctrl+l" in system_prompt("browser", (1280, 800))
