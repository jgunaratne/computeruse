"""Open models through LM Studio and similar servers: detection, coordinates, translation, and a whole session."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from conftest import no_backoff
from fake_lms import QWEN4, FakeLMStudio, llm, reply
from fastapi.testclient import TestClient

from computeruse.agent import aim
from computeruse.agent.local import (
    LocalModel,
    LocalModelClient,
    LocalServer,
    detect_local,
    find_local,
    from_chat_message,
    server_url,
    to_chat_messages,
)
from computeruse.agent.model import ModelError
from computeruse.agent.prompts import computer_tool, system_prompt
from computeruse.agent.providers import ModelCatalog
from computeruse.computer.actions import parse_action
from computeruse.computer.simulated import SimulatedComputer
from computeruse.config import Settings
from computeruse.server.app import create_app
from computeruse.telemetry.events import Usage, estimate_cost_usd

DISPLAY = (1280, 800)
TOOLS = [computer_tool("computer_20250124", DISPLAY)]
PNG = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAA="}}
QWEN = "qwen/qwen4-35b-a3b"


def settings(tmp_path, url, **kw) -> Settings:
    return Settings(data_dir=tmp_path / "data", web_dist=tmp_path / "nodist", anthropic_api_key=None, gemini_api_key=None,
                    model_provider="local", local_model_url=url, _env_file=None, **kw)  # type: ignore[call-arg]


def make(server: FakeLMStudio, model: str = QWEN, **kw) -> LocalModelClient:
    found, _, models = detect_local(server.url, server.key)
    client = LocalModelClient(find_local(models, model), found, **kw)
    client._backoff = no_backoff  # type: ignore[method-assign]
    return client


async def ask(client, messages=None, max_tokens=4096):
    try:
        return await client.create(system=system_prompt("remote", DISPLAY), tools=TOOLS, max_tokens=max_tokens,
                                   messages=messages or [{"role": "user", "content": [{"type": "text", "text": "Go"}, PNG]}])
    finally:
        await client.aclose()


# -- finding the server and its models ---------------------------------------------


@pytest.mark.parametrize("given", ["studio:1234", "http://studio:1234/", "http://studio:1234/v1", "http://studio:1234/api/v1/"])
def test_server_address_forms(given):
    assert server_url(given) == "http://studio:1234"


def test_lm_studio_models_say_what_they_can_do():
    with FakeLMStudio(models=[QWEN4, llm("a/small", "Small", context=4096), llm("b/text", "Text", vision=False),
                              llm("c/ready", "Ready", context=16384), {"type": "embedding", "key": "e"}]) as lms:
        server, reason, models = detect_local(lms.url, None)
    assert server.lm_studio and "4 models" in reason
    assert [m.id for m in models] == ["c/ready", QWEN, "a/small", "b/text"]  # ready, usable, not usable
    assert models[0].note() == "loaded, 16k context" and models[1].note() == "loads on first use"
    assert "too small" in models[2].problem() and "text-only" in models[3].problem()
    assert find_local(models, "qwen4-35b-a3b").id == QWEN and find_local(models, "nope") is None


def test_other_servers_only_list_names():
    def handler(request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen4:35b"}, {"id": "nomic-embed-text"}]})
        return httpx.Response(404)

    server, _, models = detect_local("box:11434", None, transport=httpx.MockTransport(handler))
    assert not server.lm_studio and [m.id for m in models] == ["qwen4:35b"]
    assert models[0].vision is None and models[0].problem() is None


def test_server_that_is_missing_or_wants_a_key():
    with FakeLMStudio(key="secret") as lms:
        assert "COMPUTERUSE_LOCAL_MODEL_KEY" in detect_local(lms.url, None)[1]
        assert detect_local(lms.url, "secret")[0] is not None
        assert "secret" not in repr(detect_local(lms.url, "secret")[0])
    server, reason, _ = detect_local(lms.url, None)
    assert server is None and "is its server running" in reason


def test_catalog_offers_local_models_and_finds_a_server_started_later(tmp_path):
    with FakeLMStudio() as lms:
        cat = ModelCatalog(settings(tmp_path, lms.url))
        models = {m.id: m for m in cat.models()}
        assert models[f"local:{QWEN}"].available and not models["local:openai/gpt-oss-20b"].available
        assert cat.default_model() == "local:google/gemma-4-31b"  # the one that is loaded
        assert cat.check("local:other")[0] is False and QWEN in cat.check("local:other")[1]
        assert cat.make("local:qwen4-35b-a3b").name == f"local:{QWEN}"
        port = lms.http.server_port
    cat.refresh()
    assert not cat.any_available() and cat.default_model() is None
    with FakeLMStudio(port=port):
        asyncio.run(cat.discover(force=True))
        assert cat.check(f"local:{QWEN}")[0]


def test_a_server_with_only_text_models_offers_nothing(tmp_path):
    with FakeLMStudio(models=[llm("b/text", "Text", vision=False)]) as lms:
        assert not ModelCatalog(settings(tmp_path, lms.url)).any_available()


def test_a_forced_look_finds_the_server_with_discovery_off(tmp_path):
    with FakeLMStudio() as lms:
        cat = ModelCatalog(settings(tmp_path, lms.url, model_discovery="off"), local_probe=lambda *a: (None, "down", []))
        assert not cat.any_available()
        cat._local_probe = detect_local
        assert asyncio.run(cat.discover(force=True)) is None and cat.any_available()


def test_local_models_cost_nothing_whatever_they_are_called():
    assert estimate_cost_usd("local:claude-opus-4-1", Usage(input_tokens=10**6)) is None


# -- translation ---------------------------------------------------------------------


MESSAGES = [
    {"role": "user", "content": [{"type": "text", "text": "Open Notes"}, PNG]},
    {"role": "assistant", "content": [
        {"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "Clicking."},
        {"type": "tool_use", "id": "1", "name": "computer", "input": {"action": "left_click", "coordinate": [640, 200]}},
        {"type": "tool_use", "id": "2", "name": "computer", "input": {"action": "zoom", "region": [320, 200, 960, 600]}}]},
    {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "1", "content": [{"type": "text", "text": "ok"}, PNG]},
        {"type": "tool_result", "tool_use_id": "2", "content": [
            {"type": "text", "text": "Zoomed view of screen region (320, 200)–(960, 600)\nA note"}, PNG]}]},
    {"role": "user", "content": "operator nudge"},
]


def test_messages_on_the_relative_scale():
    system, first, turn, one, two, after = to_chat_messages(system_prompt("remote", DISPLAY), MESSAGES, DISPLAY, True)
    assert "[1000, 1000]" in system["content"] and "1280x800" not in system["content"]
    assert [p["type"] for p in first["content"]] == ["text", "image_url"]
    assert turn["content"] == "Clicking."  # thoughts are not sent back
    assert [json.loads(c["function"]["arguments"]) for c in turn["tool_calls"]] == [
        {"action": "left_click", "coordinate": [500, 250]}, {"action": "zoom", "region": [250, 250, 750, 750]}]
    assert (one["role"], one["tool_call_id"], one["content"]) == ("tool", "1", "ok")
    assert "(250 + x * 0.5, 250 + y * 0.5)" in two["content"] and two["content"].endswith("A note")
    assert [p["type"] for p in after["content"]] == ["text", "image_url", "text", "image_url", "text"]  # one user message


def test_messages_in_pixels_keep_the_prompt():
    system, *_ = to_chat_messages(system_prompt("remote", DISPLAY), MESSAGES, DISPLAY, False)
    assert "1280x800 pixels" in system["content"]


CLICK = {"action": "left_click", "coordinate": [10, 20]}


@pytest.mark.parametrize("message", [
    {"content": "", "tool_calls": [{"id": "a", "function": {"name": "computer", "arguments": json.dumps(CLICK)}}]},
    {"tool_calls": [{"id": "a", "function": {"name": "left_click", "arguments": '{"coordinate": "[10, 20]"}'}}]},
    {"tool_calls": [{"id": "a", "function": {"name": "computer", "arguments": '{"action": "left_click", "coordinate": {"x": 10, "y": 20}}'}}]},
    {"tool_calls": [{"id": "a", "function": {"name": "computer", "arguments": '{"action": "left_click", "coordinate": [5, 10, 15, 30]}'}}]},
    {"content": f'<tool_call>{json.dumps({"name": "computer", "arguments": CLICK})}</tool_call>'},
    {"content": "<tool_call><function=computer><parameter=action>\nleft_click\n</parameter><parameter=coordinate>[10, 20]</parameter></function></tool_call>"},
    {"content": f"```json\n{json.dumps(CLICK)}\n```"},
    {"content": "", "reasoning_content": f"So: <tool_call>{json.dumps(CLICK)}</tool_call>"},
])
def test_the_ways_models_write_a_click(message):
    use = [b for b in from_chat_message(message) if b["type"] == "tool_use"]
    assert len(use) == 1 and use[0]["name"] == "computer" and use[0]["id"]
    assert use[0]["input"]["action"] == "left_click" and [int(v) for v in use[0]["input"]["coordinate"]] == [10, 20]


def test_thoughts_and_answers_are_told_apart():
    assert from_chat_message({"content": "<think>hm</think>The answer"}) == [
        {"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "The answer"}]
    assert from_chat_message({"content": "hm</think>The answer"})[1]["text"] == "The answer"
    assert from_chat_message({"content": 'The file holds {"action": "save"}'})[0]["type"] == "text"
    assert from_chat_message({"tool_calls": [{"function": {"name": "computer", "arguments": "{oops"}}]})[0]["input"] == {}


# -- the client ----------------------------------------------------------------------


async def test_qwen_is_loaded_with_room_and_its_scale_becomes_pixels():
    with FakeLMStudio(lambda body: reply("Clicking", {"action": "left_click", "coordinate": [750, 1000]})) as lms:
        turn = await ask(make(lms))
        assert lms.loads == [{"model": QWEN, "context_length": 32768}]
        [chat] = lms.chats  # no test click: the family is known
    assert turn.tool_uses[0]["input"]["coordinate"] == [960, 799]
    assert turn.stop_reason == "tool_use" and turn.usage.output_tokens == 60
    assert chat["reasoning_effort"] == "low" and chat["max_tokens"] == 8192
    schema = chat["tools"][0]["function"]
    assert "cursor_position" not in json.dumps(schema) and "0 to 1000" in json.dumps(schema)


@pytest.mark.parametrize("clicks, expected", [([750, 750], [960, 600]), ([955, 603], [955, 603])])
async def test_an_unknown_model_shows_its_scale_with_one_click(clicks, expected, monkeypatch):
    monkeypatch.setattr(LocalModelClient, "_found_relative", {})
    with FakeLMStudio(lambda body: reply("", {"action": "left_click", "coordinate": clicks})) as lms:
        for _ in range(2):
            turn = await ask(make(lms, "google/gemma-4-31b"))
            assert turn.tool_uses[0]["input"]["coordinate"] == expected
        assert len(lms.chats) == 3 and not lms.loads  # tested once, used twice; it was loaded already


async def test_the_aim_test_reports_hits_and_misses():
    with FakeLMStudio(lambda body: reply("", {"action": "left_click", "coordinate": [750, 750]})) as lms:
        assert (await aim.test_aim(make(lms))).ok
        missed = await aim.test_aim(make(lms, coordinates="pixels"))
        assert not missed.ok and "missed" in missed.message
        lms.answer = lambda body: reply("I see a button.")
        assert "did not click" in (await aim.test_aim(make(lms))).message


@pytest.mark.parametrize("answer, message", [
    ((400, {"error": "The number of tokens to keep exceeds the context length"}), "no longer fits"),
    ((401, {"error": "nope"}), "COMPUTERUSE_LOCAL_MODEL_KEY"),
    ((400, {"error": {"message": "bad template"}}), "bad template"),
    ((500, {"error": "crashed"}), "crashed"),
    (reply("", reasoning_content="I wonder"), "empty reply"),
])
async def test_failures_say_what_to_do(answer, message):
    with FakeLMStudio(lambda body: answer) as lms:
        with pytest.raises(ModelError, match=message):
            await ask(make(lms, max_retries=1))


async def test_a_server_without_reasoning_levels_is_asked_again_without():
    def answer(body):
        return (400, {"error": "unknown field reasoning_effort"}) if "reasoning_effort" in body else reply("Done.")

    with FakeLMStudio(answer) as lms:
        assert (await ask(make(lms))).texts == ["Done."]


async def test_a_reply_cut_off_while_thinking_is_continued_by_the_loop():
    with FakeLMStudio(lambda body: reply("", finish="length", reasoning_content="long")) as lms:
        assert (await ask(make(lms))).stop_reason == "max_tokens"


async def test_a_model_loaded_too_small_is_left_alone():
    with FakeLMStudio(models=[llm(QWEN, "Qwen4", context=4096)]) as lms:
        with pytest.raises(ModelError, match="unload it in LM Studio"):
            await ask(make(lms))
        assert not lms.loads and not lms.chats


def test_effort_is_the_nearest_the_model_knows():
    lms = LocalServer("http://x", lm_studio=True)

    def effort(levels, wanted):
        return LocalModelClient(LocalModel("m", "m", efforts=levels), lms, effort=wanted).effort

    assert effort(("off", "low", "high", "xhigh"), "minimal") == "low"
    assert effort(("off", "on"), "high") is None and effort((), "high") is None


# -- a whole session --------------------------------------------------------------------


def test_a_local_model_does_a_task_from_start_to_finish(tmp_path):
    """The model only ever sees and gives the 0-1000 scale, and the calculator still ends at 84."""
    sim = SimulatedComputer()
    dock = sim.locate("dock.calc")
    asyncio.run(sim.execute(parse_action({"action": "left_click", "coordinate": list(dock)})))  # its keys exist once it is open
    steps = ["dock.calc", "calc.1", "calc.2", "calc.*", "calc.7", "calc.="]
    points = [[round(v * 1000 / size) for v, size in zip(sim.locate(t), (sim.display.width, sim.display.height), strict=True)] for t in steps]

    def answer(body):
        done = sum(m["role"] == "assistant" for m in body["messages"])
        if done < len(points):
            return reply("Next.", {"action": "left_click", "coordinate": points[done]})
        return reply("The display shows 84.")

    with FakeLMStudio(answer) as lms, TestClient(create_app(settings(tmp_path, lms.url))) as c:
        assert f"local:{QWEN}" in [m["id"] for m in c.post("/api/models/refresh").json()["models"] if m["available"]]
        sid = c.post("/api/sessions", json={"task": "12 * 7", "backend": "simulated", "model": f"local:{QWEN}"}).json()["id"]
        orch = c.app.state.orch
        record = c.portal.call(orch.wait, sid)
        assert (record.outcome, record.steps, record.metadata["final_text"]) == ("completed", 6, "The display shows 84.")
        assert orch.runners[sid].computer.state()["apps"]["calc"]["result"] == "84"
        assert record.metadata["model_client"]["coordinates"] == "0-1000"
