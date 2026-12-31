"""Positions on a 0-1000 scale, for the models that think in it (Gemini, Qwen 3 and later).

Asked for pixels, such a model still answers on its own scale some or all of the time, and a click then misses without
any error. So it is asked for 0-1000. The transcript always holds pixels: a client translates what it sends with
`relative_messages`, and what it gets back with `convert`.
"""

from __future__ import annotations

from typing import Any


def convert(action: dict[str, Any], display: tuple[int, int], to_pixels: bool) -> dict[str, Any]:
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


def relative_text(text: str, call: dict[str, Any], display: tuple[int, int], is_error: bool) -> str:
    """The loop explains itself in pixels. Say the same on the 0-1000 scale where it matters."""
    if is_error:
        return "That position is outside the screen. Both numbers go from 0 to 1000." if "is outside the" in text else text
    region = convert(call, display, to_pixels=False).get("region")
    if call.get("action") != "zoom" or not isinstance(region, list):
        return text
    x0, y0, x1, y1 = region
    rest = text.partition("\n")[2]  # a note from the loop may follow
    return (f"Enlarged view of the region ({x0}, {y0})-({x1}, {y1}). To click something you see here at (x, y), use "
            f"({x0} + x * {(x1 - x0) / 1000:g}, {y0} + y * {(y1 - y0) / 1000:g}).") + (f"\n{rest}" if rest else "")


def relative_messages(messages: list[dict[str, Any]], display: tuple[int, int]) -> list[dict[str, Any]]:
    """The transcript with every position on the 0-1000 scale. The original is left as it is."""
    calls: dict[str, dict[str, Any]] = {}
    out = []
    for msg in messages:
        content = msg.get("content")
        if not isinstance(content, list):
            out.append(msg)
            continue
        blocks = []
        for b in content:
            if b.get("type") == "tool_use":
                calls[b.get("id", "")] = b.get("input") or {}
                b = {**b, "input": convert(b.get("input") or {}, display, to_pixels=False)}
            elif b.get("type") == "tool_result":
                call, is_error, inner = calls.get(b.get("tool_use_id", ""), {}), bool(b.get("is_error")), b.get("content")
                if isinstance(inner, str):
                    inner = relative_text(inner, call, display, is_error)
                elif inner:
                    inner = [{**i, "text": relative_text(i["text"], call, display, is_error)}
                             if i.get("type") == "text" and i.get("text") else i for i in inner]
                b = {**b, "content": inner}
            blocks.append(b)
        out.append({**msg, "content": blocks})
    return out
