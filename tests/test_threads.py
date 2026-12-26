"""Chats: each has its own history and memory, and a running task is steered rather than doubled."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from computeruse.agent.gemini import GeminiModelClient
from computeruse.server.app import create_app
from computeruse.server.threads import Note, Thread, build_context, split_notes

DONE = [{"text": "It is 42. <remember>The answer is 42</remember>", "done": True}]


@pytest.fixture
def c(settings):
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        yield client


def chat(c, script=DONE, text="What is the answer?"):
    t = c.post("/api/threads", json={"backend": "simulated", "model": "scripted"}).json()
    r = c.post(f"/api/threads/{t['id']}/messages", json={"text": text, "script": script})
    assert r.status_code == 202, r.text
    return t["id"], r.json()["session_id"]


def finish(c, sid):
    for _ in range(100):
        s = c.get(f"/api/sessions/{sid}").json()
        if s["terminal"]:
            return s
        time.sleep(0.05)
    raise AssertionError("did not finish")


def test_notes_are_kept_and_not_shown(c):
    tid, sid = chat(c)
    s = finish(c, sid)
    assert s["metadata"]["final_text"] == "It is 42."
    types = [e["type"] for e in c.get(f"/api/sessions/{sid}/events").json()]
    assert "memory.saved" in types
    t = c.get(f"/api/threads/{tid}").json()
    assert t["title"] == "What is the answer?" and [(n["text"], n["by"]) for n in t["memory"]] == [("The answer is 42", "agent")]


def test_the_next_message_knows_this_chat_and_only_this_chat(c):
    tid, sid = chat(c)
    finish(c, sid)
    other, other_sid = chat(c, [{"text": "Blue.", "done": True}], "Favourite colour?")
    finish(c, other_sid)
    orch = c.app.state.orch
    sid2 = c.post(f"/api/threads/{tid}/messages", json={"text": "And doubled?", "script": DONE}).json()["session_id"]
    prompt = orch.runners[sid2].config.system_prompt_extra
    assert "What is the answer?" in prompt and "It is 42." in prompt and "- The answer is 42" in prompt
    assert "colour" not in prompt and "Blue" not in prompt
    finish(c, sid2)
    assert len(c.get(f"/api/threads/{tid}").json()["sessions"]) == 2
    assert {t["id"] for t in c.get("/api/threads").json()} == {tid, other}


def test_a_message_steers_the_running_task(c):
    t = c.post("/api/threads", json={"backend": "simulated", "model": "scripted"}).json()["id"]
    body = {"text": "Wait", "script": [{"text": "hm", "actions": [{"action": "wait", "duration": 0.1}]}, *DONE],
            "overrides": {"start_paused": True}}
    sid = c.post(f"/api/threads/{t}/messages", json=body).json()["session_id"]
    r = c.post(f"/api/threads/{t}/messages", json={"text": "Hurry up"}).json()
    assert r["session_id"] == sid and r["started"] is False
    c.post(f"/api/sessions/{sid}/control", json={"command": "resume"})
    finish(c, sid)
    assert any(e["type"] == "user.instruction" for e in c.get(f"/api/sessions/{sid}/events").json())


def test_memory_and_settings_can_be_edited(c):
    tid = c.post("/api/threads", json={"backend": "simulated", "model": "scripted"}).json()["id"]
    note = c.post(f"/api/threads/{tid}/memory", json={"text": "Use  metric\nunits"}).json()["memory"][0]
    assert note["text"] == "Use metric units" and note["by"] == "you"
    assert c.delete(f"/api/threads/{tid}/memory/{note['id']}").json()["memory"] == []
    assert c.patch(f"/api/threads/{tid}", json={"title": "Taxes", "backend": "browser"}).json()["title"] == "Taxes"
    assert c.delete(f"/api/threads/{tid}").status_code == 204 and c.get(f"/api/threads/{tid}").status_code == 404
    gone = c.post("/api/threads", json={"backend": "vm:gone/1", "model": "scripted"}).json()["id"]
    r = c.post(f"/api/threads/{gone}/messages", json={"text": "hi", "script": DONE})
    assert r.status_code == 400 and "Choose another computer" in r.json()["detail"]


def test_context_and_notes_parsing():
    assert split_notes("a <remember> x\n y </remember> b") == ("a  b", ["x y"])
    text = build_context(Thread(backend="b", model="m", memory=[Note(text="likes tea")]), [])
    assert "likes tea" in text and "Earlier in this chat" not in text


def test_gemini_4_asks_for_thoughts_and_thinks_briefly():
    client = GeminiModelClient("gemini-helium", api_key="k")
    assert client._body("s", [], [], 10)["generationConfig"]["thinkingConfig"] == {"includeThoughts": True, "thinkingLevel": "low"}
