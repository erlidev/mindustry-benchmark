"""The `screenshot` tool: faithful render of a snapshot copy in a separate JVM, never touching the live game (docs/screenshots.md)."""

from __future__ import annotations

import base64
import struct
import time
import zlib

import pytest
from mcp_helpers import episode, needs_worker, service, text_of, with_client  # noqa: F401

from mdb.screenshot import GUTTER_LEFT, _pending_plans, text_summary


def png_rows(data: bytes) -> tuple[int, int, list[bytes]]:
    """Minimal PNG decoder for 8-bit RGB (what the render worker writes): (width, height, rows of RGB bytes)."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, w = 8, b"", 0
    h = 0
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos : pos + 8])
        body = data[pos + 8 : pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", body[:10])
            assert depth == 8 and ctype == 2, "expected 8-bit RGB"
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    raw = zlib.decompress(idat)
    stride = w * 3
    rows: list[bytes] = []
    prev = bytearray(stride)
    for r in range(h):
        f = raw[r * (stride + 1)]
        cur = bytearray(raw[r * (stride + 1) + 1 : (r + 1) * (stride + 1)])
        if f == 1:
            for i in range(3, stride):
                cur[i] = (cur[i] + cur[i - 3]) & 255
        elif f == 2:
            for i in range(stride):
                cur[i] = (cur[i] + prev[i]) & 255
        elif f == 3:
            for i in range(stride):
                left = cur[i - 3] if i >= 3 else 0
                cur[i] = (cur[i] + ((left + prev[i]) >> 1)) & 255
        elif f == 4:
            for i in range(stride):
                a = cur[i - 3] if i >= 3 else 0
                b = prev[i]
                c = prev[i - 3] if i >= 3 else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                cur[i] = (cur[i] + pred) & 255
        rows.append(bytes(cur))
        prev = cur
    return w, h, rows


def count_color(rows: list[bytes], rgb: tuple[int, int, int], tol: int = 12) -> int:
    n = 0
    r0, g0, b0 = rgb
    for row in rows:
        for i in range(0, len(row), 3):
            if abs(row[i] - r0) <= tol and abs(row[i + 1] - g0) <= tol and abs(row[i + 2] - b0) <= tol:
                n += 1
    return n


def image_of(res) -> bytes:
    imgs = [c for c in res.content if getattr(c, "type", "") == "image"]
    assert len(imgs) == 1 and imgs[0].mime_type == "image/png"
    return base64.b64decode(imgs[0].data)


# ------------------------------------------------------------------------------------------------ pure helpers


def test_pending_build_line_becomes_ghost_plans():
    plans = _pending_plans(
        [
            {"type": "build", "block": "duo", "x": 5, "y": 6, "rotation": 1},
            {"type": "build_line", "block": "conveyor", "from": {"x": 1, "y": 2}, "to": {"x": 4, "y": 2}},
            {"type": "build_line", "block": "conveyor", "from": {"x": 1, "y": 2}, "to": {"x": 1, "y": -1}},
            {"type": "deconstruct", "x": 9, "y": 9},
            {"type": "move_unit", "x": 1, "y": 1},
        ]
    )
    assert plans[0] == {"block": "duo", "x": 5, "y": 6, "rotation": 1, "pending": True}
    east = [p for p in plans if p.get("block") == "conveyor" and p["rotation"] == 0]
    assert [p["x"] for p in east] == [1, 2, 3, 4]
    south = [p for p in plans if p.get("block") == "conveyor" and p["rotation"] == 3]
    assert [p["y"] for p in south] == [2, 1, 0, -1]
    assert plans[-1] == {"breaking": True, "x": 9, "y": 9, "pending": True}


def test_text_summary_states_geometry_and_orientation():
    d = {
        "size": [540, 526],
        "view": {"x": 113, "y": 43, "w": 32, "h": 32, "scale": 16},
        "read": "+y up, ruler = tile numbers; pixel (px,py) -> tile x=113+floor((px-28)/16), y=74-floor(py/16)",
        "legend": [{"n": 1, "color": "magenta", "what": "conveyor", "count": 14}],
        "notes": ["unknown highlight 'x'"],
    }
    t = text_summary(d)
    assert "+y up" in t and "x 113..144" in t and "y 43..74" in t and f"floor((px-{GUTTER_LEFT})/16)" in t
    assert "1 magenta = conveyor (14)" in t and "note: unknown highlight" in t
    assert len(t) < 600


# ------------------------------------------------------------------------------------------------ real worker


@pytest.mark.worker
def test_screenshot_over_mcp(service, episode):  # noqa: F811
    async def go(c):
        out = {}
        await c.call_tool("get_briefing", {})
        await c.call_tool(
            "build",
            {
                "plans": [
                    {"block": "mechanical-drill", "x": 127, "y": 46},
                    {"block": "mechanical-drill", "x": 130, "y": 46},
                ]
            },
        )
        await c.call_tool(
            "build_line", {"block": "conveyor", "from": {"x": 129, "y": 45}, "to": {"x": 129, "y": 53}}
        )
        await c.call_tool("wait", {"max_ticks": 400})
        # a queued-but-unapplied plan shows as a ghost
        await c.call_tool("build", {"block": "duo", "x": 126, "y": 58, "rotation": 1})
        out["h0"] = episode.worker.state_hash()["state_hash"]
        t = time.time()
        out["plain"] = await c.call_tool("screenshot", {"x": 113, "y": 43})
        out["first_s"] = time.time() - t
        out["hl"] = await c.call_tool(
            "screenshot",
            {"x": 113, "y": 43, "highlight": ["conveyor", "copper", "plans", "nonsense-thing"], "grid": 8},
        )
        t = time.time()
        out["small"] = await c.call_tool("screenshot", {"x": 120, "y": 44, "w": 16, "h": 12, "scale": 32})
        out["warm_s"] = time.time() - t
        out["default_center"] = await c.call_tool("screenshot", {"w": 10, "h": 8, "scale": 8})
        out["too_big"] = await c.call_tool("screenshot", {"x": 0, "y": 0, "w": 64, "h": 64, "scale": 32})
        out["bad_scale"] = await c.call_tool("screenshot", {"scale": 12})
        out["h1"] = episode.worker.state_hash()["state_hash"]
        out["status"] = await c.call_tool("episode_status", {})
        return out

    o = with_client(service, episode.slots[0].token, go)

    # the game did not move, and screenshots count as ordinary tool calls
    assert o["h0"] == o["h1"]

    plain = o["plain"]
    assert not plain.is_error, text_of(plain)
    png = image_of(plain)
    w, h, rows = png_rows(png)
    assert (w, h) == (GUTTER_LEFT + 32 * 16, 32 * 16 + 14)  # 540 x 526
    assert len(png) > 20_000  # not a blank frame
    assert (
        len({row[i : i + 3] for row in rows[100:400:7] for i in range(60, 500, 9)}) > 40
    )  # real texture variety
    t = text_of(plain)
    assert "540x526" in t and "+y up" in t and "x 113..144" in t
    assert plain.structured_content["view"]["scale"] == 16 and plain.structured_content["size"] == [540, 526]
    assert "+y up" in plain.structured_content["read"]  # some clients show only structuredContent

    hl = o["hl"]
    t = text_of(hl)
    assert "magenta = conveyor (9)" in t or "magenta = conveyor (1" in t, t
    assert "cyan = copper ore" in t
    assert "plans" in t and "unknown highlight 'nonsense-thing'" in t
    _, _, hrows = png_rows(image_of(hl))
    assert count_color(hrows, (255, 48, 255)) > 100  # conveyor outlines
    assert count_color(rows, (255, 48, 255)) < 5  # absent without highlights
    legend = {e["what"]: e["count"] for e in hl.structured_content["legend"]}
    assert legend["conveyor"] >= 8 and legend["copper ore"] > 10 and legend["plans"] >= 1

    small = png_rows(image_of(o["small"]))
    assert small[:2] == (GUTTER_LEFT + 16 * 32, 12 * 32 + 14)
    assert png_rows(image_of(o["default_center"]))[:2] == (GUTTER_LEFT + 80, 64 + 14)

    for k, code in (("too_big", "invalid_params"), ("bad_scale", "invalid_params")):
        assert o[k].is_error and o[k].structured_content["error"]["code"] == code
    assert "tiles per side" in text_of(o["too_big"])
    print(
        f"screenshot latency: first {o['first_s']:.2f}s, warm {o['warm_s']:.2f}s; png {len(png) / 1024:.0f} KB"
    )
    assert o["warm_s"] < 3.0


@pytest.mark.worker
def test_render_worker_is_separate_lazy_and_stopped_with_the_episode(service, episode):  # noqa: F811
    async def go(c):
        await c.call_tool("get_briefing", {})
        before = getattr(episode, "_shots", None)
        await c.call_tool("screenshot", {})
        return before

    assert with_client(service, episode.slots[0].token, go) is None  # started lazily, by the first screenshot
    shots = episode._shots
    pid = shots.worker.pid
    assert pid and pid != episode.worker.pid
    assert (shots.worker.rss_mb() or 0) < 600
    episode.abort()
    assert shots.worker is None  # stopped with the episode
