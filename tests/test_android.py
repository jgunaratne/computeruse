"""Phones through adb, against a stand-in that runs the real shell scripts and streams real H.264."""

from __future__ import annotations

import asyncio
import io
import sys
from pathlib import Path

import pytest
from PIL import Image

from computeruse.computer.actions import parse_action
from computeruse.computer.android import AndroidComputer, key_command, list_phones, parse_devices
from computeruse.computer.base import ComputerError
from computeruse.computer.registry import BackendRegistry


@pytest.fixture
def phone(tmp_path, monkeypatch):
    adb = tmp_path / "path" / "adb"
    adb.parent.mkdir()
    adb.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).with_name("fake_adb.py")}" "$@"\n')
    adb.chmod(0o755)
    monkeypatch.setenv("PATH", str(adb.parent), prepend=":")
    monkeypatch.setenv("FAKE_ADB", str(tmp_path))
    return tmp_path


def log(phone) -> list[list[str]]:
    path = phone / "log"
    lines = [line.split("\x1f")[:-1] for line in path.read_text().split("\n") if line] if path.exists() else []
    path.write_text("")
    return lines


async def do(c: AndroidComputer, **action):
    return await c.execute(parse_action(action))


async def test_phones_are_listed_with_what_to_do(phone, settings):
    (phone / "unauthorized").touch()
    reg = BackendRegistry(settings)
    await reg.refresh()
    found = {b.id: b for b in reg.list() if b.id.startswith("android:")}
    assert "allow USB debugging" in found["android:PHONE1"].reason and not found["android:192.168.1.7:5555"].available
    (phone / "unauthorized").unlink()
    await reg.refresh(max_age=0)
    info = next(b for b in reg.list() if b.id == "android:PHONE1")
    assert info.available and info.label == "Pixel 9 (Android)" and not info.isolated
    assert isinstance(reg.create("android:PHONE1"), AndroidComputer)


async def test_no_adb_no_phones(monkeypatch):
    monkeypatch.setenv("PATH", "")
    assert await list_phones() == []


def test_a_phone_the_server_may_not_open():
    (p,) = parse_devices("List of devices attached\nABC no permissions (user in plugdev group; are your udev rules wrong?); see x\n")
    assert "plugdev" in p.problem


async def test_touches_land_where_the_picture_says(phone):
    c = AndroidComputer("PHONE1")
    await c.start()
    assert c.display.size == (706, 1568)
    assert log(phone)[-1] == ["svc", "power", "stayon", "true"]
    await do(c, action="left_click", coordinate=[353, 784])
    await do(c, action="right_click", coordinate=[353, 784])
    await do(c, action="left_click_drag", start_coordinate=[353, 1200], coordinate=[353, 400])
    tap, hold, swipe = log(phone)
    assert tap == ["input", "tap", "540", "1200"] and hold == ["input", "swipe", "540", "1200", "540", "1200", "650"]
    assert swipe == ["input", "swipe", "540", "1837", "540", "612", "400"]
    await do(c, action="double_click", coordinate=[10, 10])
    assert len(log(phone)) == 2
    await do(c, action="scroll", coordinate=[353, 1500], scroll_direction="down", scroll_amount=3)
    ((_, _, x0, y0, x1, y1, _),) = log(phone)
    assert x0 == x1 and int(y0) > int(y1) and 0.1 * 2400 < int(y1) and int(y0) < 0.9 * 2400
    assert not (await do(c, action="middle_click", coordinate=[1, 1])).ok
    await c.stop()
    assert log(phone)[-1] == ["settings", "put", "global", "stay_on_while_plugged_in", "0"]


async def test_a_finger_is_replayed_when_lifted(phone):
    c = AndroidComputer("PHONE1")
    await c.start()
    log(phone)
    await do(c, action="left_mouse_down", coordinate=[100, 1000])
    await do(c, action="mouse_move", coordinate=[100, 700])
    assert log(phone) == []
    await asyncio.sleep(0.15)
    await do(c, action="left_mouse_up", coordinate=[100, 500])
    ((_, kind, *_, ms),) = log(phone)
    assert kind == "swipe" and 140 <= int(ms) < 1000
    assert (await do(c, action="left_mouse_up", coordinate=[1, 1])).ok and log(phone) == []
    await c.stop()


async def test_a_turned_phone_keeps_the_display(phone):
    c = AndroidComputer("PHONE1")
    await c.start()
    (phone / "turned").touch()
    frame = await c.screenshot()
    assert (frame.width, frame.height) == (706, 1568)
    assert frame.image().getpixel((353, 5)) == (0, 0, 0)
    log(phone)
    await do(c, action="left_click", coordinate=[353, 784])
    assert log(phone) == [["input", "tap", "1200", "541"]]
    await c.stop()


async def test_typing_survives_the_shell(phone):
    c = AndroidComputer("PHONE1")
    await c.start()
    log(phone)
    text = "it's $HOME; `id` \"a\" && echo hacked > hacked # 100%s |<>\\ *\nnext\tone"
    assert (await do(c, action="type", text=text)).ok
    lines = log(phone)
    typed = "".join({"66": "\n", "61": "\t"}[a[2]] if a[1] == "keyevent" else a[2].replace("%s", " ") for a in lines)
    assert typed == text and not Path("hacked").exists()
    r = await do(c, action="type", text="né")
    assert not r.ok and "plain English" in r.error and log(phone) == []
    await c.stop()


@pytest.mark.parametrize("chord, command", [("Return", "keyevent 66"), ("Escape", "keyevent 4"), ("Home", "keyevent 3"), ("ctrl+a", "keycombination 113 29"),
                                            ("Recents", "keyevent 187"), ("7", "keyevent 14"), ("ctrl++", "keycombination 113 81")])
def test_keys(chord, command):
    assert key_command(chord) == f"input {command}"


def test_unknown_keys_are_refused():
    with pytest.raises(ValueError, match="Use Back, Home"):
        key_command("reboot; ls")


async def test_live_view_is_video_and_ends_on_the_exact_screen(phone, monkeypatch):
    monkeypatch.setenv("FAKE_ADB_FRAMES", "45")
    c = AndroidComputer("PHONE1")
    await c.start()
    seen, last = set(), b""
    for _ in range(200):
        last = await c.preview_jpeg()
        seen.add(last)
        await asyncio.sleep(0.02)
        if c._video.version > 15 and c._video.still[0] == c._video.version:
            break
    assert len(seen) > 15
    last = await c.preview_jpeg()
    still = Image.open(io.BytesIO(last)).convert("RGB")
    assert still.size == (706, 1568) and still.getpixel((300, 20))[0] > 200  # what screencap shows, not the last video frame
    await c.stop()


async def test_live_view_without_video(phone):
    (phone / "no_video").touch()
    c = AndroidComputer("PHONE1")
    await c.start()
    for _ in range(3):
        assert Image.open(io.BytesIO(await c.preview_jpeg())).size == (706, 1568)
        await asyncio.sleep(0.2)
    await c.stop()


async def test_unplugging_is_explained(phone):
    c = AndroidComputer("PHONE1")
    await c.start()
    (phone / "gone").touch()
    with pytest.raises(ComputerError, match="no longer connected"):
        await c.screenshot()
    await c.stop()
