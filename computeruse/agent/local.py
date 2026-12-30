"""Open models on your own hardware, through LM Studio or any server with the OpenAI chat API.

LM Studio says which models can take pictures and use tools, how large their context is and whether they are loaded
(`GET /api/v1/models`). Other servers (Ollama, llama.cpp, vLLM) only list names, so nothing is known until a model
is tried.

What needs care, compared with the hosted models:

* **Coordinates.** Qwen 3 and later give positions on a 0-1000 scale, whatever the prompt asks for; others use pixels.
  The transcript always holds pixels, and this client translates both ways. For a family it does not know, it asks
  the model to click a button in a test picture once (`aim.py`) and sees which reading hits.
* **Pictures.** `tool` messages hold text only, so a screenshot follows in a `user` message.
* **Context.** LM Studio's default can be too small for screenshots, so a model that is not loaded yet is loaded here,
  with `local_model_context` tokens.
* **Tool calls that the server did not recognise** arrive as text. The usual formats are read from there.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
import uuid
from dataclasses import dataclass, field, replace
from typing import Any

import httpx

from computeruse.agent import aim
from computeruse.agent.agent_platform import display_from_tools
from computeruse.agent.model import ModelError, ModelTurn
from computeruse.agent.prompts import ACTION_NAMES, computer_tool_schema, coordinates_note
from computeruse.telemetry.events import Usage

log = logging.getLogger("computeruse.local")

PROVIDER = "local"
DEFAULT_URL = "http://localhost:1234"
MIN_CONTEXT = 8192  # the prompt, three screenshots and an answer do not fit in less
MIN_OUTPUT = 8192  # open models think out loud, and that counts
RETRYABLE = {408, 429, 500, 502, 503, 504}
EFFORTS = ("off", "minimal", "low", "medium", "high", "xhigh")
MAX_THINKING_CHARS = 20_000
_RELATIVE_FAMILY = re.compile(r"qwen[-_]?([3-9]|\d\d)", re.I)  # Qwen 2.5 used pixels
_THINK = re.compile(r"<think>(.*?)(?:</think>|\Z)", re.S)
_TOOL_CALL = re.compile(r"<tool_call>(.*?)(?:</tool_call>|\Z)", re.S)
_PARAMETER = re.compile(r"<parameter=(\w+)>\s*(.*?)\s*</parameter>", re.S)
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


# -- the server and its models -----------------------------------------------------


@dataclass(frozen=True)
class LocalModel:
    id: str
    label: str
    vision: bool | None = None  # None: the server does not say
    tools: bool | None = None
    context: int | None = None  # of the loaded instance; None when it is not loaded
    max_context: int | None = None
    instance: str | None = None  # the loaded instance to talk to
    efforts: tuple[str, ...] = ()  # reasoning levels it accepts
    family: str = ""

    def problem(self) -> str | None:
        """Why it cannot be used, or None."""
        if self.vision is False:
            return "cannot see screenshots (text-only model)"
        if self.context is not None and self.context < MIN_CONTEXT:
            return (f"loaded with a context of {self.context} tokens, too small for screenshots: unload it in LM Studio, "
                    "and it is loaded with a larger one on first use")
        return None

    def note(self) -> str:
        if self.vision is None:
            return "the server does not say whether it can see screenshots"
        loaded = f"loaded, {self.context // 1024}k context" if self.context else "loads on first use"
        return loaded if self.tools is not False else f"{loaded}, not trained to use tools"


@dataclass(frozen=True)
class LocalServer:
    url: str  # without /v1
    api_key: str | None = field(default=None, repr=False)
    lm_studio: bool = False

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}


LocalDetection = tuple[LocalServer | None, str, list[LocalModel]]


def server_url(address: str | None) -> str:
    """`studio:1234`, `http://studio:1234/v1/` → `http://studio:1234`."""
    url = (address or DEFAULT_URL).strip().rstrip("/")
    if "://" not in url:
        url = f"http://{url}"
    return re.sub(r"/(?:api/)?v1$", "", url)


def parse_lm_studio(data: dict[str, Any]) -> list[LocalModel]:
    out = []
    for m in data.get("models") or []:
        if m.get("type") != "llm" or not m.get("key"):
            continue
        caps = m.get("capabilities") or {}
        # The largest loaded instance: the same model may be loaded twice with different settings.
        loaded = max(((i.get("config") or {}).get("context_length") or 0, i.get("id") or m["key"])
                     for i in m["loaded_instances"]) if m.get("loaded_instances") else (None, None)
        out.append(LocalModel(
            id=m["key"], label=m.get("display_name") or m["key"], vision=bool(caps.get("vision")),
            tools=bool(caps.get("trained_for_tool_use")), context=loaded[0] or None, instance=loaded[1],
            max_context=m.get("max_context_length"), family=m.get("architecture") or "",
            efforts=tuple((caps.get("reasoning") or {}).get("allowed_options") or ())))
    # Usable ones first, loaded ones before the rest.
    return sorted(out, key=lambda m: (m.problem() is not None, m.context is None, not m.tools, m.label.lower()))


def parse_openai(data: dict[str, Any]) -> list[LocalModel]:
    return [LocalModel(id=m["id"], label=m["id"]) for m in data.get("data") or []
            if m.get("id") and "embed" not in m["id"].lower()]


def detect_local(address: str | None, api_key: str | None, timeout: float = 3.0,
                 transport: httpx.BaseTransport | None = None) -> LocalDetection:
    """→ (server or None, why, its models). Synchronous and quick: it runs at startup and on every refresh."""
    server = LocalServer(server_url(address), api_key)
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout, connect=1.5), transport=transport,
                          headers=server.headers()) as http:
            resp = http.get(f"{server.url}/api/v1/models")
            if resp.status_code == 200 and isinstance(_json(resp).get("models"), list):
                models = parse_lm_studio(_json(resp))
                return replace(server, lm_studio=True), f"LM Studio at {server.url}, {len(models)} models", models
            if resp.status_code not in (401, 403):
                resp = http.get(f"{server.url}/v1/models")
            if resp.status_code in (401, 403):
                return None, f"the model server at {server.url} wants a key: set COMPUTERUSE_LOCAL_MODEL_KEY", []
            if resp.status_code != 200:
                return None, f"no model server at {server.url} ({resp.status_code})", []
            models = parse_openai(_json(resp))
            return server, f"model server at {server.url}, {len(models)} models", models
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        hint = "is its server running, and open to the network?" if address else \
            "start the server in LM Studio, or set COMPUTERUSE_LOCAL_MODEL_URL"
        return None, f"no model server at {server.url} ({type(e).__name__}): {hint}", []


def find_local(models: list[LocalModel], ref: str) -> LocalModel | None:
    """By id, or by its last part when that is unambiguous (`qwen4-35b-a3b` for `qwen/qwen4-35b-a3b`)."""
    if exact := next((m for m in models if m.id == ref), None):
        return exact
    short = [m for m in models if m.id.rsplit("/", 1)[-1] == ref]
    return short[0] if len(short) == 1 else None


def _json(resp: httpx.Response) -> dict[str, Any]:
    try:
        data = resp.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _error(resp: httpx.Response) -> str:
    error = _json(resp).get("error")
    if isinstance(error, dict):
        error = error.get("message")
    return str(error or resp.text or resp.reason_phrase)[:400]


# -- coordinates -------------------------------------------------------------------


def _convert(action: dict[str, Any], display: tuple[int, int], to_pixels: bool) -> dict[str, Any]:
    out = dict(action)
    for key, count in (("coordinate", 2), ("start_coordinate", 2), ("region", 4)):
        values = out.get(key)
        if not isinstance(values, (list, tuple)) or len(values) != count \
                or not all(isinstance(v, (int, float)) for v in values):
            continue
        scaled = []
        for i, v in enumerate(values):
            size = display[i % 2]
            if not to_pixels:
                scaled.append(round(v * 1000 / size))
            elif count == 2 and 0 <= v <= 1000:
                scaled.append(min(size - 1, round(v * size / 1000)))  # 1000 is the edge, still on the screen
            else:
                scaled.append(round(v * size / 1000))
        out[key] = scaled
    return out


def _tidy(action: dict[str, Any]) -> dict[str, Any]:
    """Small slips of small models: numbers in a string, {"x": 1, "y": 2}, a box instead of its centre."""
    out = dict(action)
    for key in ("coordinate", "start_coordinate", "region"):
        value = out.get(key)
        if isinstance(value, str):
            value = [float(n) for n in _NUMBER.findall(value)]
        elif isinstance(value, dict) and {"x", "y"} <= value.keys():
            value = [value["x"], value["y"]]
        if key != "region" and isinstance(value, (list, tuple)) and len(value) == 4 \
                and all(isinstance(v, (int, float)) for v in value):
            value = [(value[0] + value[2]) / 2, (value[1] + value[3]) / 2]
        if value is not None:
            out[key] = value
    return out


# -- transcript → chat messages ------------------------------------------------------


def to_chat_messages(system: str, messages: list[dict[str, Any]], display: tuple[int, int],
                     relative: bool) -> list[dict[str, Any]]:
    if relative:
        system = system.replace(coordinates_note(display), coordinates_note(display, relative=True))
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    calls: dict[str, dict[str, Any]] = {}

    def say(parts: list[dict[str, Any]]) -> None:
        if not parts:
            return
        if out[-1]["role"] == "user":  # some chat templates refuse two user messages in a row
            out[-1]["content"].extend(parts)
        else:
            out.append({"role": "user", "content": list(parts)})

    for msg in messages:
        content = msg.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        if msg.get("role") == "assistant":
            text = "\n".join(b["text"] for b in blocks if b.get("type") == "text" and b.get("text"))
            uses = [b for b in blocks if b.get("type") == "tool_use"]
            if not text and not uses:
                continue  # it only thought, and thoughts are not sent back
            turn: dict[str, Any] = {"role": "assistant", "content": text}
            if uses:
                turn["tool_calls"] = []
                for b in uses:
                    calls[b["id"]] = b.get("input") or {}
                    args = _convert(calls[b["id"]], display, to_pixels=False) if relative else calls[b["id"]]
                    turn["tool_calls"].append({"id": b["id"], "type": "function", "function": {
                        "name": b.get("name") or "computer", "arguments": json.dumps(args)}})
            out.append(turn)
            continue
        after: list[dict[str, Any]] = []  # every tool message has to follow its calls directly
        for b in blocks:
            if b.get("type") == "text" and b.get("text"):
                after.append({"type": "text", "text": b["text"]})
            elif b.get("type") == "image":
                after.append(_image(b))
            elif b.get("type") == "tool_result":
                inner = b.get("content")
                inner = [{"type": "text", "text": inner}] if isinstance(inner, str) else inner or []
                text = "\n".join(i["text"] for i in inner if i.get("type") == "text" and i.get("text"))
                pictures = [_image(i) for i in inner if i.get("type") == "image"]
                call = calls.get(b.get("tool_use_id", ""), {})
                if relative:
                    text = _relative_text(text, call, display, bool(b.get("is_error")))
                out.append({"role": "tool", "tool_call_id": b.get("tool_use_id", ""),
                            "content": text or ("Failed." if b.get("is_error") else "Done.")})
                if pictures:
                    after.append({"type": "text", "text": f"Screenshot after {call.get('action', 'the action')}:"})
                    after.extend(pictures)
        say(after)
    return out


def _image(block: dict[str, Any]) -> dict[str, Any]:
    src = block.get("source") or {}
    return {"type": "image_url", "image_url": {
        "url": f"data:{src.get('media_type', 'image/png')};base64,{src.get('data', '')}"}}


def _relative_text(text: str, call: dict[str, Any], display: tuple[int, int], is_error: bool) -> str:
    """The loop explains itself in pixels. Say the same on the 0-1000 scale where it matters."""
    if is_error:
        return "That position is outside the screen. Both numbers go from 0 to 1000." if "is outside the" in text else text
    region = _convert(call, display, to_pixels=False).get("region")
    if call.get("action") != "zoom" or not isinstance(region, list):
        return text
    x0, y0, x1, y1 = region
    rest = text.partition("\n")[2]  # a note from the loop may follow
    return (f"Enlarged view of the region ({x0}, {y0})-({x1}, {y1}). To click something you see here at (x, y), use "
            f"({x0} + x * {(x1 - x0) / 1000:g}, {y0} + y * {(y1 - y0) / 1000:g}).") + (f"\n{rest}" if rest else "")


# -- reply → transcript ----------------------------------------------------------------


def from_chat_message(message: dict[str, Any]) -> list[dict[str, Any]]:
    """An assistant message → canonical blocks, with coordinates as the model gave them."""
    text = message.get("content")
    if isinstance(text, list):
        text = "".join(p.get("text") or "" for p in text if isinstance(p, dict))
    text = text or ""
    thinking = str(message.get("reasoning_content") or message.get("reasoning") or "")
    for m in _THINK.finditer(text):
        thinking += m[1]
    text = _THINK.sub("", text)
    if "</think>" in text:  # the template opened the tag in the prompt
        before, _, text = text.partition("</think>")
        thinking += before

    actions = [(c.get("id"), (c.get("function") or {}).get("name"), _arguments((c.get("function") or {}).get("arguments")))
               for c in message.get("tool_calls") or []]
    if not actions:
        text, found = _calls_in_text(text)
        if not found and not text.strip():
            _, found = _calls_in_text(thinking, tagged_only=True)
        actions = [(None, "computer", a) for a in found]

    blocks: list[dict[str, Any]] = []
    if thinking.strip():
        blocks.append({"type": "thinking", "thinking": thinking.strip()[:MAX_THINKING_CHARS]})
    if text.strip():
        blocks.append({"type": "text", "text": text.strip()})
    for call_id, name, action in actions:
        if name in ACTION_NAMES and "action" not in action:  # it called the action as if it were the tool
            name, action = "computer", {"action": name, **action}
        blocks.append({"type": "tool_use", "id": call_id or f"call_{uuid.uuid4().hex[:16]}", "name": name or "computer",
                       "input": _tidy(action)})
    return blocks


def _arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw, strict=False)
        except ValueError:
            return {}  # the loop answers "missing required field 'action'", and the model tries again
    return raw if isinstance(raw, dict) else {}


def _as_action(obj: Any) -> dict[str, Any] | None:
    if isinstance(obj, dict) and isinstance(obj.get("arguments"), (dict, str)):
        obj = _arguments(obj["arguments"])
    return obj if isinstance(obj, dict) and obj.get("action") in ACTION_NAMES else None


def _calls_in_text(text: str, tagged_only: bool = False) -> tuple[str, list[dict[str, Any]]]:
    """Tool calls the server passed on as text → (what is left, the actions)."""
    found: list[dict[str, Any]] = []
    for m in _TOOL_CALL.finditer(text):
        if parameters := _PARAMETER.findall(m[1]):  # <function=computer><parameter=action>...
            action = _as_action({k: _value(k, v) for k, v in parameters})
        else:
            action = _as_action(_arguments(m[1].strip()))
        if action:
            found.append(action)
    if found:
        return _TOOL_CALL.sub("", text), found
    if tagged_only:
        return text, []
    decoder, i = json.JSONDecoder(strict=False), text.find("{")
    while i >= 0:
        try:
            obj, _ = decoder.raw_decode(text, i)
        except ValueError:
            obj = None
        if action := _as_action(obj):
            return text[:i].replace("```json", "").replace("```", ""), [action]  # one: what follows is a guess
        i = text.find("{", i + 1)
    return text, []


def _value(key: str, raw: str) -> Any:
    if key in ("action", "text", "scroll_direction"):
        return raw
    try:
        return json.loads(raw)
    except ValueError:
        return raw


# -- client ----------------------------------------------------------------------------


class LocalModelClient:
    provider = PROVIDER
    _found_relative: dict[tuple[str, str], bool] = {}  # (server, model) → what the test click showed

    def __init__(self, model: LocalModel, server: LocalServer, *, coordinates: str = "auto", context: int = 32768,
                 effort: str | None = None, max_retries: int = 4, timeout: float = 600.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.name = f"{PROVIDER}:{model.id}"
        self.model = model
        self.server = server
        self.coordinates = coordinates
        self.context = context
        self.max_retries = max_retries
        self.effort = self._pick_effort(effort)
        self.relative: bool | None = None  # decided before the first request
        self._ready = False
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0), headers=server.headers(),
                                       transport=transport)

    def describe(self) -> dict[str, Any]:
        return {"provider": self.provider, "model": self.model.id, "server": self.server.url,
                "coordinates": {True: "0-1000", False: "pixels", None: None}[self.relative],
                "context": self.model.context, "reasoning_effort": self.effort}

    async def aclose(self) -> None:
        await self._http.aclose()

    def _pick_effort(self, wanted: str | None) -> str | None:
        """The nearest level the model knows. Without a wish, "low": a step is one click, and thinking takes long here."""
        levels = [e for e in EFFORTS if e in self.model.efforts and e != "off"]
        if not levels:
            return wanted if not self.server.lm_studio else None
        at = EFFORTS.index(wanted or "low")
        return min(levels, key=lambda e: abs(EFFORTS.index(e) - at))

    # -- getting ready -----------------------------------------------------------------

    async def _prepare(self) -> None:
        if self.server.lm_studio:
            await self._load()
        if self.coordinates != "auto":
            self.relative = self.coordinates == "relative"
        elif _RELATIVE_FAMILY.search(f"{self.model.id} {self.model.family}"):
            self.relative = True
        else:
            key = (self.server.url, self.model.id)
            if key not in self._found_relative:
                self._found_relative[key] = await self._test_click()
            self.relative = self._found_relative[key]
        self._ready = True

    async def _load(self) -> None:
        """Make sure the model is loaded with enough context. Never unloads anything: that is the owner's choice."""
        try:
            resp = await self._http.get(f"{self.server.url}/api/v1/models")
        except httpx.HTTPError as e:
            raise ModelError(f"LM Studio at {self.server.url} does not answer: {type(e).__name__}") from e
        current = find_local(parse_lm_studio(_json(resp)), self.model.id) if resp.status_code == 200 else None
        self.model = current or self.model
        if problem := self.model.problem():
            raise ModelError(f"{self.model.label}: {problem}")
        if self.model.instance:
            return
        context = min(self.context, self.model.max_context or self.context)
        log.info("loading %s with a context of %d tokens", self.model.id, context)
        try:
            resp = await self._http.post(f"{self.server.url}/api/v1/models/load",
                                         json={"model": self.model.id, "context_length": context})
        except httpx.HTTPError as e:
            raise ModelError(f"LM Studio stopped answering while loading {self.model.label}: {type(e).__name__}") from e
        if resp.status_code != 200:
            raise ModelError(f"LM Studio could not load {self.model.label}: {_error(resp)}")
        self.model = replace(self.model, context=context, instance=_json(resp).get("instance_id") or self.model.id)

    async def _test_click(self) -> bool:
        """True when its click only makes sense on a 0-1000 scale."""
        self.relative = False
        request = aim.request()
        turn = await self._complete(request["system"], request["messages"], request["tools"], request["max_tokens"])
        point = aim.clicked(turn)
        if point is None:
            log.warning("%s did not click in the coordinate test; assuming pixels", self.name)
            return False
        miss_pixels = max(abs(point[0] - aim.CENTRE[0]), abs(point[1] - aim.CENTRE[1]))
        miss_relative = max(abs(point[0] - 750), abs(point[1] - 750))
        log.info("%s clicked %s in the coordinate test (pixels off by %d, 0-1000 off by %d)", self.name, point,
                 miss_pixels, miss_relative)
        return miss_relative < miss_pixels

    # -- requests ----------------------------------------------------------------------

    async def create(self, *, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                     max_tokens: int) -> ModelTurn:
        started = time.perf_counter()
        if not self._ready:
            await self._prepare()
        turn = await self._complete(system, messages, tools, max_tokens)
        turn.latency_ms = (time.perf_counter() - started) * 1000
        return turn

    def _body(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
              max_tokens: int) -> dict[str, Any]:
        display = display_from_tools(tools)
        tool = computer_tool_schema(display, relative=bool(self.relative))
        if self.model.context:
            max_tokens = min(max(max_tokens, MIN_OUTPUT), self.model.context // 2)
        body: dict[str, Any] = {
            "model": self.model.instance or self.model.id,
            "messages": to_chat_messages(system, messages, display, bool(self.relative)),
            "tools": [{"type": "function", "function": {
                "name": tool["name"], "description": tool["description"], "parameters": tool["input_schema"]}}],
            "max_tokens": max_tokens, "stream": False,
        }
        if self.effort:
            body["reasoning_effort"] = self.effort
        return body  # temperature and the like stay with the server, which knows the model's defaults

    async def _complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                        max_tokens: int) -> ModelTurn:
        attempt = 0
        while True:
            body = self._body(system, messages, tools, max_tokens)
            try:
                resp = await self._http.post(f"{self.server.url}/v1/chat/completions", json=body)
            except httpx.TimeoutException as e:
                raise ModelError(f"{self.model.label} gave no answer in time: a smaller model or a faster computer "
                                 "may be needed") from e
            except httpx.HTTPError as e:
                failure = f"the model server at {self.server.url} does not answer: {type(e).__name__}"
            else:
                if resp.status_code == 200:
                    if turn := self._parse(_json(resp), display_from_tools(tools), attempt):
                        return turn
                    failure = f"{self.model.label} returned an empty reply"
                else:
                    failure = self._refusal(resp)
                    if failure is None:
                        continue
            attempt += 1
            if attempt > self.max_retries:
                raise ModelError(f"{failure} (after {self.max_retries} retries)")
            log.warning("%s: attempt %d: %s", self.name, attempt, failure[:160])
            await self._backoff(attempt)

    def _refusal(self, resp: httpx.Response) -> str | None:
        """Something to retry, as text; None to try again at once with a changed request. Otherwise raises."""
        message = _error(resp)
        if resp.status_code == 400 and self.effort and "reasoning" in message.lower():
            log.warning("%s: reasoning_effort rejected (%s); leaving it out", self.name, message[:120])
            self.effort = None
            return None
        if resp.status_code in (401, 403):
            raise ModelError(f"the model server refused the key ({resp.status_code}): check COMPUTERUSE_LOCAL_MODEL_KEY")
        if re.search(r"context (?:length|size|window)|n_ctx|exceed\w* .*context", message, re.I):
            raise ModelError(f"the conversation no longer fits {self.model.label}'s context ({message}): load it with a "
                             "larger one, or raise COMPUTERUSE_LOCAL_MODEL_CONTEXT")
        if resp.status_code not in RETRYABLE:
            raise ModelError(f"{self.model.label}: the server answered {resp.status_code}: {message}")
        return f"{self.model.label}: the server answered {resp.status_code}: {message}"

    async def _backoff(self, attempt: int) -> None:
        await asyncio.sleep(min(30.0, (2 ** attempt) * 0.5 + random.random()))

    def _parse(self, data: dict[str, Any], display: tuple[int, int], attempt: int) -> ModelTurn | None:
        choice = (data.get("choices") or [{}])[0]
        blocks = from_chat_message(choice.get("message") or {})
        uses = [b for b in blocks if b["type"] == "tool_use"]
        cut_off = choice.get("finish_reason") == "length"
        if not cut_off and not any(b["type"] != "thinking" for b in blocks):
            return None  # taken as an answer, silence would end the task as if it were done
        if self.relative:
            for b in uses:
                b["input"] = _convert(b["input"], display, to_pixels=True)
        usage = data.get("usage") or {}
        cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
        return ModelTurn(
            content=blocks, stop_reason="tool_use" if uses else "max_tokens" if cut_off else "end_turn", retries=attempt,
            usage=Usage(input_tokens=max(0, int(usage.get("prompt_tokens") or 0) - cached),
                        output_tokens=int(usage.get("completion_tokens") or 0), cache_read_input_tokens=cached),
            model=data.get("model") or self.model.id)
