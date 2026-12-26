"""Stands in for `adb` with one phone attached (see test_android.py). State lives in the folder $FAKE_ADB."""

import io
import os
import subprocess
import sys
import time
from pathlib import Path

HOME = Path(os.environ["FAKE_ADB"])
SIZE = (1080, 2400)


def flag(name: str) -> bool:
    return (HOME / name).exists()


def picture(n: int, size: tuple[int, int]):
    from PIL import Image, ImageDraw

    img = Image.new("RGB", size, (30, 60, 90))
    y = n * 8 % size[1]
    ImageDraw.Draw(img).rectangle([0, y, size[0], y + size[1] // 12], fill=(240, 200, 40))
    return img


def main() -> None:
    args = sys.argv[1:]
    if args[:1] == ["devices"]:
        state = "unauthorized usb:1-1 transport_id:1" if flag("unauthorized") else "device usb:1-1 product:x model:Pixel_9 device:x transport_id:1"
        print(f"List of devices attached\nPHONE1                 {state}\n192.168.1.7:5555       offline transport_id:2\n")
        return
    assert args[:2] == ["-s", "PHONE1"], args
    if flag("gone"):
        sys.exit("adb: device 'PHONE1' not found")
    if args[2:] == ["shell", "sh"]:
        bin_dir = HOME / "bin"
        if not bin_dir.exists():
            bin_dir.mkdir()
            for tool in ("input", "svc", "settings"):
                (bin_dir / tool).write_text(f'#!/bin/sh\nfor a in {tool} "$@"; do printf "%s\\037" "$a"; done >> "{HOME}/log"\necho >> "{HOME}/log"\n'
                                            + ('[ "$1" = get ] && echo 0\n' if tool == "settings" else "") + "exit 0\n")
                (bin_dir / tool).chmod(0o755)
        sys.exit(subprocess.run(["sh"], stdin=sys.stdin, env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}).returncode)
    assert args[2] == "exec-out", args
    if args[3] == "screencap -p":
        out = io.BytesIO()
        picture(0, SIZE[::-1] if flag("turned") else SIZE).save(out, "PNG")
        sys.stdout.buffer.write(out.getvalue())
        return
    assert args[3].startswith("screenrecord --output-format=h264"), args
    if flag("no_video"):
        sys.exit("cannot record")
    import av

    w, h = map(int, args[3].split("--size ")[1].split()[0].split("x"))
    codec = av.CodecContext.create("libx264", "w")
    codec.width, codec.height, codec.pix_fmt, codec.framerate = w, h, "yuv420p", 30
    codec.options = {"preset": "ultrafast", "tune": "zerolatency"}
    start = time.time()
    for n in range(int(os.environ.get("FAKE_ADB_FRAMES", "90"))):
        for packet in codec.encode(av.VideoFrame.from_image(picture(n, (w, h)))):
            sys.stdout.buffer.write(bytes(packet))
        sys.stdout.buffer.flush()
        time.sleep(max(0, start + n / 30 - time.time()))
    time.sleep(30)  # nothing moves any more


main()
