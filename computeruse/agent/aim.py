"""Can this model click what it sees? One request with a picture of a button at a known place.

Models disagree on what a coordinate is: pixels, or a position on a 0-1000 scale. A wrong guess does not fail, it
just makes every click miss. The button is where the two readings are far apart, so one click tells them apart.
"""

from __future__ import annotations

import base64
import io
import time
from dataclasses import dataclass
from functools import cache
from typing import Any

from PIL import Image, ImageDraw

from computeruse.agent.model import ModelClient, ModelTurn
from computeruse.agent.prompts import computer_tool, system_prompt

DISPLAY = (1280, 800)
BUTTON = (880, 570, 1040, 630)  # x0, y0, x1, y1
CENTRE = (960, 600)  # on a 0-1000 scale: (750, 750)
TASK = "Click the centre of the blue button once. Do nothing else."


@cache
def _picture() -> str:
    image = Image.new("RGB", DISPLAY, "#e8e8ec")
    draw = ImageDraw.Draw(image)
    draw.rectangle((160, 100, 1120, 700), fill="white", outline="#9a9aa2")
    draw.rectangle((160, 100, 1120, 140), fill="#d0d0d8")
    draw.text((180, 113), "Untitled", fill="black", font_size=16)
    draw.rectangle((680, 570, 840, 630), fill="#d0d0d8")
    draw.text((728, 588), "Cancel", fill="black", font_size=20)
    draw.rectangle(BUTTON, fill="#1565d8")
    draw.text((946, 588), "OK", fill="white", font_size=20)
    out = io.BytesIO()
    image.save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


def request(max_tokens: int = 4096) -> dict[str, Any]:
    """The arguments for `ModelClient.create`."""
    return {
        "system": system_prompt("remote", DISPLAY), "tools": [computer_tool("computer_20250124", DISPLAY)],
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": TASK},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _picture()}}]}],
    }


def clicked(turn: ModelTurn) -> tuple[float, float] | None:
    for use in turn.tool_uses:
        point = (use.get("input") or {}).get("coordinate")
        if isinstance(point, (list, tuple)) and len(point) == 2:
            return float(point[0]), float(point[1])
    return None


@dataclass
class AimResult:
    ok: bool
    message: str
    seconds: float
    point: tuple[float, float] | None = None


async def test_aim(client: ModelClient) -> AimResult:
    started = time.perf_counter()
    turn = await client.create(**request())
    seconds = time.perf_counter() - started
    point = clicked(turn)
    if point is None:
        said = " ".join(turn.texts)[:200]
        return AimResult(False, f"it did not click; it said: {said or 'nothing'}", seconds)
    x0, y0, x1, y1 = BUTTON
    at = f"({point[0]:.0f}, {point[1]:.0f})"
    if x0 <= point[0] <= x1 and y0 <= point[1] <= y1:
        return AimResult(True, f"hit the button at {at}", seconds, point)
    return AimResult(False, f"missed: clicked {at}, the button is around {CENTRE}", seconds, point)


test_aim.__test__ = False  # type: ignore[attr-defined]  # not a pytest test
