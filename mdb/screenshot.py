"""``screenshot`` tool backend: a faithful rendering of the real game for a tile rectangle (docs/screenshots.md).

The live episode worker is never asked to draw. For every screenshot the service takes the live worker's ``snapshot`` (a read-only
``SaveIO`` write, the same call keyframes use), restores it into a second, lazily started JVM (``mdb.worker.Main --render``) and
draws there with the game's own renderer code over a software batch (``mdb.worker.render``). The render JVM is stopped with the
episode. If the live state hash is unchanged since the last screenshot the restore is skipped, so several views of one moment cost
only the drawing.
"""

from __future__ import annotations

import base64
import logging
import threading
import time
from pathlib import Path
from typing import Any

from .api_types import ApiError
from .worker_client import WorkerClient, WorkerError, worker_built

log = logging.getLogger("mdb.screenshot")

MAX_SAVED = 60
RENDER_JVM_ARGS = ("-XX:+UseSerialGC", "-Xmx600m", "-Xss4m")
MAX_TILES = 64
MAX_PIXELS = 1280  # longest side of the plot area, in pixels (keeps images context-cheap)
DEFAULT_TILES = 32
DEFAULT_SCALE = 16
SCALES = (8, 16, 32)
GUTTER_LEFT = 28  # pixels left of the plot (tile-number ruler); mirrors Annotate.GUTTER_LEFT


class ScreenshotService:
    """Owns the render worker of one episode."""

    def __init__(self, live: Any, data_dir: Path, *, factory: Any = None, save_dir: Path | None = None):
        self.live = live
        self.data_dir = Path(data_dir)
        self.save_dir = (
            Path(save_dir) if save_dir else None
        )  # copies of what the agent saw, for operators (<= MAX_SAVED)
        self._factory = factory
        self.worker: Any = None
        self._lock = threading.Lock()
        self._restored_hash: str | None = None
        self.shots = 0
        self.last_ms: dict[str, float] = {}

    # -- lifecycle -----------------------------------------------------------------------------

    def _start(self) -> Any:
        if self.worker is not None and getattr(self.worker, "proc", True) is not None:
            return self.worker
        if self._factory is not None:
            w = self._factory(self.data_dir / "render")
        else:
            if not worker_built():
                raise ApiError("not_available", "screenshots need the built engine and worker")
            w = WorkerClient(self.data_dir / "render", jvm_args=RENDER_JVM_ARGS, render=True)
        t0 = time.monotonic()
        w.start()
        log.info("render worker started in %.2fs", time.monotonic() - t0)
        self.worker = w
        self._restored_hash = None
        return w

    def close(self) -> None:
        with self._lock:
            w, self.worker = self.worker, None
            self._restored_hash = None
        if w is not None:
            try:
                w.close()
            except Exception:  # noqa: BLE001
                try:
                    w.kill()
                except Exception:  # noqa: BLE001
                    pass

    # -- the tool ------------------------------------------------------------------------------

    def shot(
        self, slot_index: int, team: str | None, args: dict[str, Any], pending: list[dict[str, Any]]
    ) -> tuple[dict[str, Any], bytes]:
        """Render for a slot. ``pending`` are the slot's validated-but-unapplied actions (shown as ghost plans)."""
        scale = int(args.get("scale") or DEFAULT_SCALE)
        if scale not in SCALES:
            raise ApiError(
                "invalid_params", f"scale must be one of {list(SCALES)} (pixels per tile)", valid=list(SCALES)
            )
        w = int(args.get("w") or DEFAULT_TILES)
        h = int(args.get("h") or DEFAULT_TILES)
        if not (1 <= w <= MAX_TILES and 1 <= h <= MAX_TILES):
            raise ApiError(
                "invalid_params",
                f"w and h must be 1..{MAX_TILES} tiles; split larger areas into several screenshots",
            )
        if max(w, h) * scale > MAX_PIXELS:
            fit = MAX_PIXELS // scale
            raise ApiError(
                "invalid_params",
                f"{w}x{h} tiles at {scale} px/tile is too large an image; use at most {fit} tiles per side at this scale, or a smaller scale",
                max_tiles_per_side=fit,
            )
        highlight = [str(s) for s in (args.get("highlight") or [])][:8]
        grid = args.get("grid") or 0
        if grid is True:
            grid = 8
        grid = int(grid)

        with self._lock:
            t0 = time.monotonic()
            worker = self._start()
            sp = self.live.call("slot_plans", {"slot": slot_index})
            x, y = args.get("x"), args.get("y")
            if x is None or y is None:  # centre on the builder, else the core
                c = sp.get("unit") or sp.get("core") or {"x": 0, "y": 0}
                x, y = int(c["x"]) - w // 2, int(c["y"]) - h // 2
            plans = [dict(p) for p in sp.get("plans", [])]
            plans += _pending_plans(pending)
            cur = self.live.state_hash().get("state_hash")
            log.debug("screenshot: live hash %s restored %s", cur, self._restored_hash)
            restore_ms = snap_ms = 0.0
            if cur is None or cur != self._restored_hash:
                ts = time.monotonic()
                snap = self.live.snapshot()
                snap_ms = (time.monotonic() - ts) * 1000
                ts = time.monotonic()
                worker.restore(snap)
                restore_ms = (time.monotonic() - ts) * 1000
                self._restored_hash = cur
            ts = time.monotonic()
            params: dict[str, Any] = {
                "x": int(x),
                "y": int(y),
                "w": w,
                "h": h,
                "scale": scale,
                "plans": plans,
            }
            if team:
                params["team"] = team
            if highlight:
                params["highlight"] = highlight
            if grid:
                params["grid"] = grid
            r = worker.call("render", params)
            render_ms = (time.monotonic() - ts) * 1000
            self.shots += 1
            self.last_ms = {
                "total": round((time.monotonic() - t0) * 1000, 1),
                "snapshot": round(snap_ms, 1),
                "restore": round(restore_ms, 1),
                "render": round(render_ms, 1),
            }
        png = base64.b64decode(r.pop("png"))
        if self.save_dir is not None and self.shots <= MAX_SAVED:
            try:
                self.save_dir.mkdir(parents=True, exist_ok=True)
                (self.save_dir / f"{self.shots:03d}-tick{r['view'].get('tick', 0)}.png").write_bytes(png)
            except OSError:
                pass
        r.pop("stats", None)
        r.pop("draw_error_kinds", None)
        return _compact(r), png


def _pending_plans(pending: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ghost plans for actions validated but not yet applied (applied at the next wait)."""
    out: list[dict[str, Any]] = []
    for a in pending:
        t = a.get("type")
        if t == "build" and "block" in a and "x" in a and "y" in a:
            out.append(
                {
                    "block": a["block"],
                    "x": a["x"],
                    "y": a["y"],
                    "rotation": a.get("rotation", 0),
                    "pending": True,
                }
            )
        elif t == "build_line" and "block" in a:
            f, to = a["from"], a["to"]
            dx, dy = to["x"] - f["x"], to["y"] - f["y"]
            n = max(abs(dx), abs(dy))
            rot = a.get("rotation")
            if rot is None:
                rot = (0 if dx > 0 else 2) if abs(dx) >= abs(dy) and dx != 0 else (1 if dy > 0 else 3)
            for i in range(min(n + 1, 200)):
                px = f["x"] + (round(dx * i / n) if n else 0)
                py = f["y"] + (round(dy * i / n) if n else 0)
                out.append({"block": a["block"], "x": px, "y": py, "rotation": rot, "pending": True})
        elif t == "deconstruct" and "x" in a and "y" in a:
            out.append({"breaking": True, "x": a["x"], "y": a["y"], "pending": True})
    return out[:400]


def _compact(r: dict[str, Any]) -> dict[str, Any]:
    """The structured result: size, view, how to read pixels as tiles, legend, notes (clients may show only this, not the text)."""
    v = r["view"]
    x, y, w, h, s = v["x"], v["y"], v["w"], v["h"], v["scale"]
    out: dict[str, Any] = {
        "size": [r["width"], r["height"]],
        "view": {"x": x, "y": y, "w": w, "h": h, "scale": s, "tick": v.get("tick")},
        "read": f"+y up, ruler = tile numbers; pixel (px,py) -> tile x={x}+floor((px-{GUTTER_LEFT})/{s}), y={y + h - 1}-floor(py/{s})",
    }
    for k in ("legend", "notes"):
        if r.get(k):
            out[k] = r[k]
    return out


def text_summary(d: dict[str, Any]) -> str:
    """Terse text that accompanies the image: geometry, how to map pixels to tiles, the legend."""
    v = d["view"]
    x, y, w, h = v["x"], v["y"], v["w"], v["h"]
    lines = [
        f"screenshot {d['size'][0]}x{d['size'][1]} px: tiles x {x}..{x + w - 1}, y {y}..{y + h - 1} at {v['scale']} px/tile; {d['read']}"
    ]
    for e in d.get("legend", []):
        lines.append(f"{e['n']} {e['color']} = {e['what']} ({e['count']})")
    for n in d.get("notes", []):
        lines.append("note: " + n)
    return "\n".join(lines)


__all__ = ["ScreenshotService", "WorkerError", "text_summary"]
