"""Layout planner of the generic survival reference bot: reads the terrain around the core through ``observe_region`` and
plans (1) mechanical drills on the nearest copper field with belts into the core, and (2) router chains on the last
stretch of each belt with duos beside the routers, so the turrets refill from the drills without any unit work.

Pure functions over a :class:`Terrain`; the bot (``mdb/refbots.py``) scans, plans and builds through the MCP tools.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

ROT = {(1, 0): 0, (0, 1): 1, (-1, 0): 2, (0, -1): 3}


@dataclass
class Terrain:
    """Tiles around the core: ``blocked`` (not buildable) and ``ore`` {(x, y): item}."""

    x0: int
    y0: int
    w: int
    h: int
    blocked: set[tuple[int, int]] = field(default_factory=set)
    ore: dict[tuple[int, int], str] = field(default_factory=dict)

    def inside(self, x: int, y: int) -> bool:
        return self.x0 <= x < self.x0 + self.w and self.y0 <= y < self.y0 + self.h

    def free(self, x: int, y: int, taken: set[tuple[int, int]]) -> bool:
        return self.inside(x, y) and (x, y) not in self.blocked and (x, y) not in taken


def parse_region(r: dict[str, Any]) -> Terrain:
    """An ``observe_region`` result (layers block, ore, floor requested) -> Terrain."""
    x0, y0, w, h = r["x"], r["y"], r["w"], r["h"]
    t = Terrain(x0, y0, w, h)

    def cells(layer: str):
        lay = r.get(layer)
        if not isinstance(lay, dict):
            return
        legend = lay["legend"]
        for i, row in enumerate(lay["rows"]):
            y = y0 + h - 1 - i
            for j, ch in enumerate(row):
                name = legend.get(ch)
                if ch != "." and name and name not in ("none", "empty"):
                    yield x0 + j, y, name

    for x, y, _name in cells("block"):
        t.blocked.add((x, y))
    for x, y, name in cells("ore"):
        if not name.endswith("-wall"):
            t.ore[(x, y)] = name
    floor = r.get("floor")
    if isinstance(floor, dict):
        legend = floor["legend"]
        for i, row in enumerate(floor["rows"]):
            y = y0 + h - 1 - i
            for j, ch in enumerate(row):
                name = legend.get(ch, "")
                if "deep" in name or name in ("space", "empty", "air"):
                    t.blocked.add((x0 + j, y))
    return t


def _drill_spots(
    t: Terrain, item: str, row: int, vertical: bool, lo: int, hi: int, taken: set, min_ore: int = 2
) -> list[tuple[int, int, int]]:
    """2x2 drill origins flanking a belt on line ``row`` (y if horizontal, x if vertical) for positions lo..hi, with the
    number of ore tiles of ``item`` under each (>= 3). Returns (origin_x, origin_y, ore_count) in position order."""
    out = []
    for p in range(lo, hi + 1, 2):
        for side in (1, -2):
            ox, oy = (row + side, p) if vertical else (p, row + side)
            tiles = [(ox + a, oy + b) for a in (0, 1) for b in (0, 1)]
            if any(not t.free(x, y, taken) for x, y in tiles):
                continue
            n = sum(1 for tl in tiles if t.ore.get(tl) == item)
            other = max(
                [
                    sum(1 for tl in tiles if t.ore.get(tl) == o)
                    for o in {t.ore.get(tl) for tl in tiles} - {None, item}
                ]
                or [0]
            )
            # a drill mines the item with the most tiles under it; require ours to be the strict majority and >= min_ore
            if n >= min_ore and n > other:
                out.append((ox, oy, n))
    return out


def plan_field(
    t: Terrain,
    core: tuple[int, int],
    core_size: int,
    item: str,
    taken: set[tuple[int, int]],
    max_drills: int,
    avoid_faces: set[tuple[int, int]] | None = None,
) -> dict[str, Any] | None:
    """Best straight belt through the ``item`` field nearest the core plus a BFS path from its core-side end to a free core
    face tile. Returns {drills: [(x, y)], belt: [(x, y, rot)], path_len} or None."""
    cx, cy = core
    pts = [p for p, i in t.ore.items() if i == item and p not in taken]
    if not pts:
        return None
    half = core_size // 2
    # candidate belt lines: every row/column that crosses the field
    best: tuple[float, dict[str, Any]] | None = None
    for vertical in (False, True):
        coords = sorted({(p[0] if vertical else p[1]) for p in pts})
        for row in coords:
            along = [
                (p[1] if vertical else p[0])
                for p in pts
                if (p[0] if vertical else p[1]) in (row - 2, row - 1, row, row + 1)
            ]
            if not along:
                continue
            lo, hi = min(along), max(along)
            spots = _drill_spots(t, item, row, vertical, lo - (lo % 2), hi, taken)
            if len(spots) < 3:
                continue

            # keep the spots closest to the core end of the belt
            def pos(s: tuple[int, int, int], vertical: bool = vertical) -> int:
                return s[1] if vertical else s[0]

            target = cy if vertical else cx
            spots.sort(key=lambda s: abs(pos(s) - target))
            chosen = spots[:max_drills]
            ps = [pos(s) for s in chosen]
            lo_p, hi_p = min(ps), max(ps) + 1
            belt_tiles = [((row, q) if vertical else (q, row)) for q in range(lo_p, hi_p + 1)]
            if any(not t.free(x, y, taken) for x, y in belt_tiles):
                continue
            dtiles = {(s[0] + a_, s[1] + b_) for s in chosen for a_ in (0, 1) for b_ in (0, 1)}
            if dtiles & set(belt_tiles):
                continue
            # the belt flows to the end nearer the core
            to_low = abs(lo_p - target) <= abs(hi_p - target)
            sign = -1 if to_low else 1
            axis = (0, sign) if vertical else (sign, 0)
            ordered = list(reversed(belt_tiles)) if to_low else belt_tiles
            exit_tile = ordered[-1]
            forbidden = taken | dtiles | set(belt_tiles)
            path = _route(t, exit_tile, axis, (cx, cy), half, forbidden, avoid_faces or set())
            if path is None:
                continue
            ore_total = sum(s[2] for s in chosen)
            dist = abs(exit_tile[0] - cx) + abs(exit_tile[1] - cy)
            score = ore_total * 10 - len(path) * 3 - dist
            if best is None or score > best[0]:
                belt_steps = [(x, y, ROT[axis]) for x, y in ordered]
                drills = [(s[0], s[1]) for s in chosen]
                best = (
                    score,
                    {"drills": drills, "belt": belt_steps, "path": path, "ore": ore_total, "dtiles": dtiles},
                )
    return best[1] if best else None


def _route(
    t: Terrain,
    start: tuple[int, int],
    start_dir: tuple[int, int],
    core: tuple[int, int],
    half: int,
    forbidden: set[tuple[int, int]],
    avoid: set[tuple[int, int]],
) -> list[tuple[int, int, int]] | None:
    """BFS from the tile after ``start`` (in ``start_dir``) to any tile edge-adjacent to the core footprint. Returns conveyor
    steps (x, y, rot), the last pointing into the core."""
    cx, cy = core
    lo_x, hi_x = cx - half, cx + half
    lo_y, hi_y = cy - half, cy + half
    core_tiles = {(x, y) for x in range(lo_x, hi_x + 1) for y in range(lo_y, hi_y + 1)}
    s = (start[0] + start_dir[0], start[1] + start_dir[1])

    # already adjacent to the core
    def adj_core(p: tuple[int, int]) -> tuple[int, int] | None:
        for d in ROT:
            q = (p[0] + d[0], p[1] + d[1])
            if q in core_tiles:
                return d
        return None

    if s in core_tiles:
        return []
    if not t.free(s[0], s[1], forbidden):
        return None
    prev: dict[tuple[int, int], tuple[int, int] | None] = {s: None}
    dq = deque([s])
    goal = None
    while dq:
        p = dq.popleft()
        if adj_core(p) is not None and p not in avoid:
            goal = p
            break
        for d in ROT:
            q = (p[0] + d[0], p[1] + d[1])
            if q in prev or q in core_tiles or not t.free(q[0], q[1], forbidden):
                continue
            prev[q] = p
            dq.append(q)
    if goal is None:
        return None
    chain = []
    p: tuple[int, int] | None = goal
    while p is not None:
        chain.append(p)
        p = prev[p]
    chain.reverse()
    steps = []
    for i, p in enumerate(chain):
        if i + 1 < len(chain):
            n = chain[i + 1]
            d = (n[0] - p[0], n[1] - p[1])
        else:
            d = adj_core(p)  # type: ignore[assignment]
        steps.append((p[0], p[1], ROT[d]))
    return steps


def chain_on_path(
    t: Terrain,
    belt_and_path: list[tuple[int, int, int]],
    taken: set[tuple[int, int]],
    routers: int = 4,
    spacing: int = 1,
    core: tuple[int, int] | None = None,
    max_dist: int = 16,
) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Pick router positions on the straight stretches nearest the core end, and the duo tiles beside them.

    Returns (routers, duos). A router tile must have a conveyor before and after it in the same direction (so the chain
    stays a line) and at least one free side tile for a duo; duos never sit on other planned tiles."""
    n = len(belt_and_path)
    pos = {(x, y): i for i, (x, y, _r) in enumerate(belt_and_path)}
    used = set(taken) | set(pos)
    routers_out: list[tuple[int, int]] = []
    duos: list[tuple[int, int]] = []
    last_router = n + 10
    for i in range(n - 2, 1, -1):
        if len(routers_out) >= routers:
            break
        if last_router - i < spacing + 1:
            continue
        x, y, r = belt_and_path[i]
        if core is not None and abs(x - core[0]) + abs(y - core[1]) > max_dist:
            continue
        px, py, pr = belt_and_path[i - 1]
        nx, ny, nr = belt_and_path[i + 1]
        if not (pr == r and (nr == r or i + 1 == n - 1)):
            continue
        dx, dy = [(1, 0), (0, 1), (-1, 0), (0, -1)][r]
        if (px + dx, py + dy) != (x, y) or (x + dx, y + dy) != (nx, ny):
            continue
        sides = [(x - dy, y + dx), (x + dy, y - dx)]
        ok = [s for s in sides if t.free(s[0], s[1], used)]
        if not ok:
            continue
        routers_out.append((x, y))
        for s in ok:
            duos.append(s)
            used.add(s)
        last_router = i
    return routers_out, duos
