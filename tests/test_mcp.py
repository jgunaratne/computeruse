"""An outside agent drives a computer over MCP: same session, guardrails and recording as with a model."""

from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from computeruse.config import Settings
from computeruse.server import external
from computeruse.server.app import create_app


@pytest.fixture
def client(tmp_path):
    settings = Settings(data_dir=tmp_path, model_discovery="off", _env_file=None)
    with TestClient(create_app(settings), base_url="http://localhost") as c:
        yield c


def rpc(client, method, params=None, **kw):
    r = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, **kw)
    assert r.status_code == 200, r.text
    return r.json()


def call(client, name, **args):
    """The text of the answer, its images, and whether it is an error."""
    result = rpc(client, "tools/call", {"name": name, "arguments": args})["result"]
    text = "\n".join(c["text"] for c in result["content"] if c["type"] == "text")
    return text, [c for c in result["content"] if c["type"] == "image"], result["isError"]


def open_session(client, task="Look around"):
    text, images, failed = call(client, "computer_open", computer="simulated", task=task)
    assert not failed and task in text and len(images) == 1
    return text.split("Session id: ")[1].split("\n")[0]


def test_protocol(client):
    assert rpc(client, "initialize", {"protocolVersion": "2025-03-26"})["result"]["protocolVersion"] == "2025-03-26"
    assert rpc(client, "initialize", {"protocolVersion": "1999"})["result"]["protocolVersion"] == "2025-06-18"
    tools = {t["name"]: t for t in rpc(client, "tools/list")["result"]["tools"]}
    assert set(tools) == {"computer_list", "computer_open", "computer_act", "computer_wait", "computer_close"}
    assert tools["computer_act"]["inputSchema"]["required"] == ["session", "action"]
    assert rpc(client, "nope")["error"]["code"] == -32601
    assert client.post("/api/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    assert client.post("/api/mcp", content="{", headers={"content-type": "application/json"}).status_code == 400


def test_a_web_page_cannot_reach_it_without_asking(client):
    body = '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
    assert client.post("/api/mcp", content=body, headers={"content-type": "text/plain"}).status_code == 415


def test_drives_a_session_to_the_end(client):
    assert '"id": "simulated"' in call(client, "computer_list")[0]
    sid = open_session(client)
    _, images, failed = call(client, "computer_act", session=sid, action="left_click", coordinate=[40, 40], say="Trying the dock",
                             toolAction="Clicking", toolSummary="A click")  # what Antigravity adds
    assert not failed and base64.b64decode(images[0]["data"]).startswith(b"\x89PNG")
    text, _, failed = call(client, "computer_act", session=sid, action="left_click", coordinate=[99999, 1])
    assert failed and "outside" in text  # and the session goes on
    assert call(client, "computer_close", session=sid, summary="All seen")[0] == "Closed."
    session = client.get(f"/api/sessions/{sid}", params={"include_events": True}).json()
    assert (session["outcome"], session["steps"], session["metadata"]["final_text"]) == ("completed", 2, "All seen")
    assert "Trying the dock" in [e["data"].get("text") for e in session["events"]]
    text, _, _ = call(client, "computer_act", session=sid, action="screenshot")
    assert "The session is over" in text


def test_risky_actions_still_wait_for_a_person(client, monkeypatch):
    monkeypatch.setattr(external, "ANSWER_WITHIN_S", 0.3)
    sid = open_session(client)
    risky = dict(session=sid, action="type", text="sudo rm -rf /")
    assert "approve" in call(client, "computer_act", **risky)[0]
    assert call(client, "computer_act", **risky)[2]  # one at a time
    assert "approve" in call(client, "computer_wait", session=sid)[0]
    client.post(f"/api/sessions/{sid}/control", json={"command": "reject"})
    text, _, failed = call(client, "computer_wait", session=sid)
    assert failed and "declined" in text
    assert "Nothing is running" in call(client, "computer_wait", session=sid)[0]


def test_a_person_can_stop_it_while_the_agent_thinks(client):
    sid = open_session(client)
    client.post(f"/api/sessions/{sid}/control", json={"command": "cancel"})
    text, _, _ = call(client, "computer_wait", session=sid)
    assert "The session is over (cancelled)" in text


def test_mistakes_are_explained(client):
    assert "computer_open" in call(client, "computer_act", session="nope", action="screenshot")[0]
    assert call(client, "computer_open", computer="toaster", task="x")[2]
    assert "missing: task" in call(client, "computer_open", computer="simulated")[0]
