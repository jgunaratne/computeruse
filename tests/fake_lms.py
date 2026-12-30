"""A stand-in LM Studio: lists, loads and answers over HTTP. Run it (`python tests/fake_lms.py PORT`) to try the console."""

from __future__ import annotations

import json
import sys
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


def llm(key: str, name: str, *, vision: bool = True, tools: bool = True, context: int | None = None,
        reasoning: list[str] | None = None, architecture: str = "") -> dict[str, Any]:
    loaded = [{"id": key, "config": {"context_length": context}}] if context else []
    return {"type": "llm", "key": key, "display_name": name, "architecture": architecture, "loaded_instances": loaded,
            "max_context_length": 1048576, "capabilities": {
                "vision": vision, "trained_for_tool_use": tools,
                **({"reasoning": {"allowed_options": reasoning, "default": "high"}} if reasoning else {})}}


QWEN4 = llm("qwen/qwen4-35b-a3b", "Qwen4 35B A3B", reasoning=["off", "low", "high", "xhigh"], architecture="qwen4_moe")
MODELS = [QWEN4, llm("google/gemma-4-31b", "Gemma 4 31B", context=40960), llm("openai/gpt-oss-20b", "gpt-oss 20B", vision=False),
          {"type": "embedding", "key": "text-embedding-nomic", "display_name": "Nomic Embed"}]


def reply(text: str = "", *actions: dict[str, Any], finish: str | None = None, **message: Any) -> dict[str, Any]:
    calls = [{"id": f"c{i}", "type": "function", "function": {"name": "computer", "arguments": json.dumps(a)}}
             for i, a in enumerate(actions)]
    return {"model": "fake", "usage": {"prompt_tokens": 4000, "completion_tokens": 60}, "choices": [{
        "finish_reason": finish or ("tool_calls" if calls else "stop"),
        "message": {"role": "assistant", "content": text, **({"tool_calls": calls} if calls else {}), **message}}]}


class FakeLMStudio:
    """`answer(request body)` returns a chat completion, or (status, body)."""

    def __init__(self, answer: Callable[[dict[str, Any]], Any] = lambda body: reply("Done."),
                 models: list[dict[str, Any]] | None = None, key: str | None = None, port: int = 0) -> None:
        self.models = json.loads(json.dumps(MODELS if models is None else models))
        self.answer, self.key = answer, key
        self.loads: list[dict[str, Any]] = []
        self.chats: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _send(self, status: int, body: Any) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self, body: dict[str, Any] | None) -> None:
                if outer.key and self.headers.get("Authorization") != f"Bearer {outer.key}":
                    return self._send(401, {"error": {"message": "invalid api token"}})
                got = outer.handle(self.path, body)
                self._send(*got) if isinstance(got, tuple) else self._send(200, got)

            def do_GET(self) -> None:
                self._handle(None)

            def do_POST(self) -> None:
                self._handle(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

        self.http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def handle(self, path: str, body: dict[str, Any] | None) -> Any:
        if path == "/api/v1/models":
            return {"models": self.models}
        if path == "/api/v1/models/load" and body:
            self.loads.append(body)
            model = next(m for m in self.models if m["key"] == body["model"])
            model["loaded_instances"] = [{"id": body["model"], "config": {"context_length": body["context_length"]}}]
            return {"type": "llm", "instance_id": body["model"], "status": "loaded"}
        if path == "/v1/chat/completions" and body:
            self.chats.append(body)
            return self.answer(body)
        return 404, {"error": f"unexpected endpoint {path}"}

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()

    def __enter__(self) -> FakeLMStudio:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


if __name__ == "__main__":
    server = FakeLMStudio(port=int(sys.argv[1]) if len(sys.argv) > 1 else 1234)
    print(f"stand-in LM Studio at {server.url}")
    threading.Event().wait()
