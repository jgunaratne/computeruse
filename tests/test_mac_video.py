"""The Mac's live view, against a server that packs real H.264 the way ghost-mac's H264StreamService does."""

from __future__ import annotations

import asyncio
import io

import av
import websockets
from PIL import Image

from computeruse.computer.ghostmac import MacVideo


def pack(size: int, nal: bytes) -> bytes:
    return len(nal).to_bytes(size, "big") + nal


async def mac(ws):
    assert ws.request.path == "/stream" and ws.request.headers["authorization"] == "Bearer tok"
    codec = av.CodecContext.create("libx264", "w")
    codec.width, codec.height, codec.pix_fmt, codec.framerate = 960, 540, "yuv420p", 20
    codec.options = {"preset": "ultrafast", "tune": "zerolatency", "profile": "baseline", "x264-params": "slices=1"}
    for n in range(20):
        frame = av.VideoFrame.from_image(Image.new("RGB", (960, 540), (n * 10, 0, 0)))
        for packet in codec.encode(frame):
            nals = [x.strip(b"\0") if x[0] & 31 in (7, 8) else x for x in bytes(packet).replace(b"\0\0\0\1", b"\0\0\1").split(b"\0\0\1") if x]
            params = {x[0] & 31: x for x in nals}
            if 7 in params:
                await ws.send(b"\1" + pack(2, params[7]) + pack(2, params[8]))
            await ws.send(bytes([2, 1 if 7 in params else 0]) + b"".join(pack(4, x) for x in nals if x[0] & 31 in (1, 5)))
        await asyncio.sleep(0.05)
    await asyncio.sleep(5)


async def test_every_frame_arrives_at_once_and_the_end_is_sharp():
    async def screenshot():
        return Image.new("RGB", (1280, 720), "white")

    async with websockets.serve(mac, "127.0.0.1", 0) as server:
        video = MacVideo(f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", "tok", screenshot)
        for _ in range(100):
            jpeg = await video.jpeg(60)
            await asyncio.sleep(0.02)
            if video.version == 20 and video.still[0] == 20:
                break
        assert video.version == 20  # none held back
        assert video.frame.to_image().getpixel((5, 5))[0] > 170
        jpeg = await video.jpeg(60)
        assert Image.open(io.BytesIO(jpeg)).size == (1280, 720)
        await video.stop()


async def test_a_mac_without_video_falls_back_to_screenshots():
    taken = 0

    async def screenshot():
        nonlocal taken
        taken += 1
        return Image.new("RGB", (1280, 720), "white")

    video = MacVideo("http://127.0.0.1:9", "tok", screenshot)
    for _ in range(4):
        assert (await video.jpeg(60)).startswith(b"\xff\xd8")
        await asyncio.sleep(0.05)
    assert video.failed and taken >= 3
    await video.stop()
