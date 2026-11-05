#!/usr/bin/env python3
"""Determinism check: run scenarios in fresh JVMs with the same seed and compare per-section state hashes.

Each *case* is a scripted scenario (construction, enemy waves, an attack map with an enemy RTS/buildAi base, commanded
units that exercise ControlPathfinder and formations). The script drives the worker through the RPC (including the
test-only ``debug_*`` methods, enabled with ``-Dmdb.debug.rpc=true``), steps to checkpoints every ``--interval`` ticks
and records ``state_hash`` plus every section digest. Three experiments:

  fresh       N independent JVMs, same seed, whole run; all traces must be identical.
  snap-fresh  one JVM runs to tick S and snapshots; N fresh JVMs restore it and run M more ticks; traces must match.
  snap-same   in one JVM: run to S, snapshot, continue (trace C), restore twice (traces R1, R2) -> R1 == R2, and R1
              must equal the fresh-JVM restore trace. C vs R1 is reported for information only (a snapshot is a branch
              point: bullets in flight, AI state and pathfinder caches are not saved).

Usage:
  uv run engine/scripts/determinism_check.py list
  uv run engine/scripts/determinism_check.py fresh construction --runs 10 --ticks 36000
  uv run engine/scripts/determinism_check.py all --runs 10                 # every case, every experiment
  options: --seed N --interval T --parallel 1|2 --jvm-extra "-XX:hashCode=1" --out DIR --json FILE

Memory: at most ``--parallel`` (default 1, max 2) worker JVMs run at once, each with -Xmx512m.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures as cf
import copy
import json
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mdb import worker_client as wc  # noqa: E402

if os.environ.get("MDB_ENGINE_JAR"):  # e.g. a scratch build; assets stay in engine/dist/assets
    wc.ENGINE_JAR = Path(os.environ["MDB_ENGINE_JAR"])
if os.environ.get("MDB_WORKER_JAR"):
    wc.WORKER_JAR = Path(os.environ["MDB_WORKER_JAR"])

BASE_JVM = ("-XX:+UseSerialGC", "-Xmx512m", "-Xss4m", "-Dmdb.debug.rpc=true")
DEFAULT_SEED = 12345

# ----------------------------------------------------------------------------------------------------------------
# scenario helpers


class Grid:
    """A scanned window around a point: free/ore/wall per tile, plus a set of tiles we have already used."""

    def __init__(self, scan: dict[str, Any]):
        self.t: dict[tuple[int, int], tuple[bool, str, bool]] = {}
        for e in scan["tiles"]:
            self.t[(e["x"], e["y"])] = (e["free"], e["ore"], e["wall"])
        self.used: set[tuple[int, int]] = set()
        self.spawns = [(s["x"], s["y"]) for s in scan["spawns"]]

    def free(self, x: int, y: int) -> bool:
        v = self.t.get((x, y))
        return bool(v and v[0]) and (x, y) not in self.used

    def ore(self, x: int, y: int) -> str:
        v = self.t.get((x, y))
        return v[1] if v else ""

    def reserve(self, tiles) -> None:
        self.used.update(tiles)


def block_tiles(x: int, y: int, size: int) -> list[tuple[int, int]]:
    o = -((size - 1) // 2)
    return [(x + dx + o, y + dy + o) for dx in range(size) for dy in range(size)]


D4 = [(1, 0), (0, 1), (-1, 0), (0, -1)]


def core_ring(core: tuple[int, int]) -> set[tuple[int, int]]:
    cx, cy = core
    ring = set()
    for x in range(cx - 1, cx + 2):
        for y in range(cy - 1, cy + 2):
            for dx, dy in D4:
                p = (x + dx, y + dy)
                if abs(p[0] - cx) > 1 or abs(p[1] - cy) > 1:
                    ring.add(p)
    return ring


def route(grid: Grid, starts: list[tuple[int, int]], goals: set[tuple[int, int]], limit: int = 60):
    """BFS over free tiles from any start to any goal tile; returns the tile path or None."""
    prev: dict[tuple[int, int], tuple[int, int] | None] = {}
    q: collections.deque[tuple[int, int]] = collections.deque()
    for s in starts:
        if grid.free(*s) and s not in prev:
            prev[s] = None
            q.append(s)
    while q:
        p = q.popleft()
        if p in goals:
            path = []
            cur: tuple[int, int] | None = p
            while cur is not None:
                path.append(cur)
                cur = prev[cur]
            return path[::-1]
        for dx, dy in D4:
            n = (p[0] + dx, p[1] + dy)
            if n not in prev and grid.free(*n) and abs(n[0] - starts[0][0]) < limit * 2:
                prev[n] = p
                q.append(n)
    return None


def conveyor_plans(path: list[tuple[int, int]], core: tuple[int, int]) -> list[dict[str, Any]]:
    plans = []
    for i, (x, y) in enumerate(path):
        if i + 1 < len(path):
            nx, ny = path[i + 1]
        elif abs(x - core[0]) >= 2:  # last tile, beside the core footprint: push sideways into it
            nx, ny = x + (-1 if x > core[0] else 1), y
        else:
            nx, ny = x, y + (-1 if y > core[1] else 1)
        rot = D4.index((nx - x, ny - y)) if (nx - x, ny - y) in D4 else 0
        plans.append({"block": "conveyor", "x": x, "y": y, "rotation": rot})
    return plans


def drill_sites(grid: Grid, ore: str, center: tuple[int, int], n: int, size: int = 2):
    cand = []
    for (x, y), (_free, o, _w) in grid.t.items():
        if o != ore:
            continue
        tiles = block_tiles(x, y, size)
        if all(grid.free(*t) and grid.ore(*t) == ore for t in tiles):
            cand.append((abs(x - center[0]) + abs(y - center[1]), x, y))
    cand.sort()
    out = []
    for _d, x, y in cand:
        tiles = block_tiles(x, y, size)
        if all(grid.free(*t) for t in tiles):
            grid.reserve(tiles)
            out.append((x, y, tiles))
            if len(out) >= n:
                break
    return out


def economy_plans(grid: Grid, core: tuple[int, int], ore: str, n: int) -> list[dict[str, Any]]:
    """Mechanical drills on `ore` near the core, each with its own BFS-routed conveyor into the core."""
    plans: list[dict[str, Any]] = []
    goals = {p for p in core_ring(core) if grid.free(*p)}
    for x, y, tiles in drill_sites(grid, ore, core, n):
        border = []
        for tx, ty in tiles:
            for dx, dy in D4:
                p = (tx + dx, ty + dy)
                if p not in tiles and p not in border and grid.free(*p):
                    border.append(p)
        grid.reserve(tiles)
        path = route(grid, border, goals)
        plans.append({"block": "mechanical-drill", "x": x, "y": y, "rotation": 0})
        if path:
            grid.reserve(path)
            plans.extend(conveyor_plans(path, core))
    return plans


def ring_positions(grid: Grid, core: tuple[int, int], radius: int, step: int, size: int = 1):
    """Free positions on a square ring around the core."""
    out = []
    cx, cy = core
    pts = []
    for i in range(-radius, radius + 1, step):
        pts += [(cx + i, cy + radius), (cx + i, cy - radius), (cx + radius, cy + i), (cx - radius, cy + i)]
    for p in pts:
        tiles = block_tiles(p[0], p[1], size)
        if all(grid.free(*t) for t in tiles) and p not in out:
            grid.reserve(tiles)
            out.append(p)
    return out


def power_cluster(grid: Grid, near: tuple[int, int]) -> list[dict[str, Any]]:
    """Solar panels + battery + node (linked) as instant placements; links go through the node's config."""
    pts = []
    for r in range(3, 14):
        for dx in range(-r, r + 1):
            for dy in (-r, r):
                for p in ((near[0] + dx, near[1] + dy), (near[0] + dy, near[1] + dx)):
                    if grid.free(*p) and p not in pts:
                        pts.append(p)
        if len(pts) >= 8:
            break
    pts = pts[:8]
    grid.reserve(pts)
    if len(pts) < 8:
        return []
    node, rest = pts[0], pts[1:]
    out = [{"block": "power-node", "x": node[0], "y": node[1]}]
    for i, p in enumerate(rest):
        out.append({"block": "battery" if i == 0 else "solar-panel", "x": p[0], "y": p[1]})
    for p in rest:
        out.append(
            {
                "block": "power-node",
                "x": node[0],
                "y": node[1],
                "config": {"link": list(p)},
                "only_config": True,
            }
        )
    return out


# ----------------------------------------------------------------------------------------------------------------
# cases


@dataclass
class Ctx:
    core: tuple[int, int] = (0, 0)
    enemy_cores: list[tuple[int, int]] = field(default_factory=list)
    grid: Grid | None = None
    data: dict[str, Any] = field(default_factory=dict)


Event = Callable[[wc.WorkerClient, Ctx], None]


@dataclass
class Case:
    name: str
    map: str
    mode: str
    rules: dict[str, Any]
    desc: str
    setup: Callable[[wc.WorkerClient, Ctx], None]
    events: Callable[[], dict[int, Event]]
    scan_radius: int = 45


def place(c, placements):
    if placements:
        c.call("debug_place", {"placements": placements})


def give_all(c, items):
    for item, n in items.items():
        c.call("debug_core", {"item": item, "amount": n})


def my_core(c) -> tuple[int, int]:
    o = c.observe()
    for core in o["cores"]:
        if core["team"] == "sharded":
            return core["x"], core["y"]
    raise RuntimeError("no core")


def init_ctx(c, case: Case) -> Ctx:
    ctx = Ctx()
    o = c.observe()
    ctx.core = next((x["x"], x["y"]) for x in o["cores"] if x["team"] == "sharded")
    ctx.enemy_cores = [(x["x"], x["y"]) for x in o["cores"] if x["team"] != "sharded"]
    ctx.grid = Grid(c.call("debug_scan", {"cx": ctx.core[0], "cy": ctx.core[1], "r": case.scan_radius}))
    return ctx


def build_defences(c, ctx: Ctx, duos=8, hails=4, arcs=3, copper_ammo=24):
    g = ctx.grid
    assert g is not None
    pl = []
    for x, y in ring_positions(g, ctx.core, 6, 3)[:duos]:
        pl.append({"block": "duo", "x": x, "y": y, "rotation": 1})
        ctx.data.setdefault("duos", []).append((x, y))
    for x, y in ring_positions(g, ctx.core, 8, 4)[:hails]:
        pl.append({"block": "hail", "x": x, "y": y, "rotation": 1})
        ctx.data.setdefault("hails", []).append((x, y))
    place(c, pl)
    for x, y in ctx.data.get("duos", []):
        c.call("debug_give", {"x": x, "y": y, "item": "graphite", "amount": copper_ammo})
    for x, y in ctx.data.get("hails", []):
        c.call("debug_give", {"x": x, "y": y, "item": "graphite", "amount": 10})
    if arcs:
        pc = power_cluster(g, ctx.core)
        pl = list(pc)
        arc_pos = ring_positions(g, ctx.core, 4, 3)[:arcs]
        for x, y in arc_pos:
            pl.append({"block": "arc", "x": x, "y": y, "rotation": 1})
        place(c, pl)
        if pc:
            node = (pc[0]["x"], pc[0]["y"])
            place(
                c,
                [
                    {
                        "block": "power-node",
                        "x": node[0],
                        "y": node[1],
                        "config": {"link": [x, y]},
                        "only_config": True,
                    }
                    for x, y in arc_pos
                ],
            )


def refill(c, ctx: Ctx):
    for x, y in ctx.data.get("duos", []):
        c.call("debug_give", {"x": x, "y": y, "item": "graphite", "amount": 12})
    for x, y in ctx.data.get("hails", []):
        c.call("debug_give", {"x": x, "y": y, "item": "graphite", "amount": 6})


# -- construction -----------------------------------------------------------------------------------------------


def setup_construction(c, ctx: Ctx):
    give_all(c, {"copper": 4000, "lead": 2000, "graphite": 800, "silicon": 600, "titanium": 400})
    g = ctx.grid
    assert g is not None
    # reserve the core footprint
    g.reserve(block_tiles(ctx.core[0], ctx.core[1], 3))
    build_defences(c, ctx, duos=8, hails=4, arcs=3)
    plans = economy_plans(g, ctx.core, "ore-copper", 5)
    r = c.call("debug_build", {"x": ctx.core[0], "y": ctx.core[1] + 4, "plans": plans})
    ctx.data["builders"] = [r["unit_id"]]
    ctx.data["plans0"] = len(plans)


def ev_construction(stage: int) -> Event:
    def fn(c, ctx: Ctx):
        g = ctx.grid
        assert g is not None
        if stage == 1:
            plans = economy_plans(g, ctx.core, "ore-lead", 4) + economy_plans(g, ctx.core, "ore-coal", 3)
        elif stage == 2:
            plans = []
            for x, y in ring_positions(g, ctx.core, 10, 2)[:14]:
                plans.append({"block": "copper-wall", "x": x, "y": y, "rotation": 0})
            for x, y in ring_positions(g, ctx.core, 12, 5, size=2)[:4]:
                plans.append({"block": "scatter", "x": x, "y": y, "rotation": 1})
        else:
            plans = []
            for x, y in ring_positions(g, ctx.core, 9 + stage, 3)[:10]:
                plans.append({"block": "duo", "x": x, "y": y, "rotation": 1})
        if plans:
            c.call("debug_build", {"x": ctx.core[0] + 3, "y": ctx.core[1] - 4, "plans": plans})
        refill(c, ctx)

    return fn


def events_construction() -> dict[int, Event]:
    ev: dict[int, Event] = {1200 * i: ev_construction(i) for i in range(1, 8)}
    return ev


# -- enemy waves ------------------------------------------------------------------------------------------------


def setup_waves(c, ctx: Ctx):
    give_all(c, {"copper": 2000, "lead": 1000, "graphite": 600, "silicon": 300})
    g = ctx.grid
    assert g is not None
    g.reserve(block_tiles(ctx.core[0], ctx.core[1], 3))
    build_defences(c, ctx, duos=10, hails=4, arcs=4)
    c.call("debug_spawn", {"unit": "dagger", "x": ctx.core[0], "y": ctx.core[1] + 8, "count": 6})
    c.call("debug_spawn", {"unit": "flare", "x": ctx.core[0] + 6, "y": ctx.core[1] + 6, "count": 3})
    c.call("debug_spawn", {"unit": "nova", "x": ctx.core[0] - 6, "y": ctx.core[1] + 8, "count": 3})


def ev_waves(c, ctx: Ctx):
    refill(c, ctx)
    c.call("debug_spawn", {"unit": "dagger", "x": ctx.core[0], "y": ctx.core[1] + 9, "count": 2})


def events_waves() -> dict[int, Event]:
    return {2400 * i: ev_waves for i in range(1, 15)}


# -- attack map with enemy RTS + build AI -------------------------------------------------------------------------


def setup_attack(c, ctx: Ctx):
    give_all(c, {"copper": 2000, "lead": 1000, "graphite": 400, "silicon": 400})
    g = ctx.grid
    assert g is not None
    g.reserve(block_tiles(ctx.core[0], ctx.core[1], 3))
    build_defences(c, ctx, duos=8, hails=3, arcs=2)
    c.call("debug_spawn", {"unit": "dagger", "x": ctx.core[0], "y": ctx.core[1] + 8, "count": 10})
    c.call("debug_spawn", {"unit": "mace", "x": ctx.core[0] + 4, "y": ctx.core[1] + 8, "count": 4})
    ctx.data["stats0"] = c.call("debug_stats")


def ev_attack(stage: int) -> Event:
    def fn(c, ctx: Ctx):
        refill(c, ctx)
        tgt = (
            ctx.enemy_cores[stage % len(ctx.enemy_cores)]
            if ctx.enemy_cores
            else (ctx.core[0], ctx.core[1] + 40)
        )
        c.call("debug_spawn", {"unit": "dagger", "x": ctx.core[0], "y": ctx.core[1] + 9, "count": 4})
        c.call("debug_command", {"x": tgt[0], "y": tgt[1] - 6})
        # enemy squads under RtsAI (CommandAI units of the rtsAi team): it assigns squads and targets
        for k, (ex, ey) in enumerate(ctx.enemy_cores):
            c.call(
                "debug_spawn",
                {
                    "team": "crux",
                    "unit": ("dagger", "mace", "fortress")[(stage + k) % 3],
                    "x": ex,
                    "y": ey - 6,
                    "count": 5 + (stage % 3),
                },
            )

    return fn


def events_attack() -> dict[int, Event]:
    return {3000 * i: ev_attack(i) for i in range(1, 12)}


# -- commanded units (ControlPathfinder + formations) --------------------------------------------------------------


def setup_commanded(c, ctx: Ctx):
    give_all(c, {"copper": 2000, "lead": 1000, "graphite": 400, "silicon": 400})
    g = ctx.grid
    assert g is not None
    g.reserve(block_tiles(ctx.core[0], ctx.core[1], 3))
    build_defences(c, ctx, duos=6, hails=2, arcs=0)
    cx, cy = ctx.core
    c.call("debug_spawn", {"unit": "dagger", "x": cx, "y": cy + 8, "count": 20})
    c.call("debug_spawn", {"unit": "mace", "x": cx + 5, "y": cy + 8, "count": 8})
    c.call(
        "debug_spawn", {"unit": "atrax", "x": cx - 5, "y": cy + 8, "count": 6}
    )  # legged: ControlPathfinder legs cost
    c.call("debug_spawn", {"unit": "nova", "x": cx - 10, "y": cy + 8, "count": 6})
    c.call("debug_spawn", {"unit": "flare", "x": cx, "y": cy + 14, "count": 6})
    c.call("debug_spawn", {"unit": "crawler", "x": cx + 10, "y": cy + 8, "count": 6})
    # candidate destinations: free ground tiles far from the core, in a deterministic order
    dests = sorted(
        [p for p, (free, _o, _w) in g.t.items() if free and 25 <= abs(p[0] - cx) + abs(p[1] - cy) <= 60],
        key=lambda p: (p[0] * 31 + p[1] * 17) % 97,
    )
    ctx.data["dests"] = dests[:40]


def ev_command(i: int) -> Event:
    def fn(c, ctx: Ctx):
        dests = ctx.data.get("dests") or [(ctx.core[0], ctx.core[1] + 30)]
        d = dests[(i * 7) % len(dests)]
        c.call("debug_command", {"x": d[0], "y": d[1], "queue": i % 3 == 2})
        # change terrain under the paths: walls placed at tile positions near the destination
        g = ctx.grid
        assert g is not None
        pl = []
        for k in range(6):
            p = (d[0] - 3 + k, d[1] + 2)
            if g.free(*p):
                g.reserve([p])
                pl.append({"block": "copper-wall", "x": p[0], "y": p[1]})
        place(c, pl)
        if i % 4 == 1:
            c.call("debug_command", {"x": ctx.core[0], "y": ctx.core[1] + 10, "unit": "dagger"})
        refill(c, ctx)

    return fn


def events_commanded() -> dict[int, Event]:
    return {900 * i: ev_command(i) for i in range(1, 40)}


# sharded blocks take 1/25 of the damage so cores survive 36,000 ticks of fighting (the step would stop at core_destroyed)
TOUGH = {"1": {"blockHealthMultiplier": 25.0}}

HEAL_EVERY = 300


def with_heal(events: Callable[[], dict[int, Event]]) -> Callable[[], dict[int, Event]]:
    """Adds a core heal every HEAL_EVERY ticks (before the case's own event at that tick) so the 36,000-tick horizon is
    reached even when the scenario's fights go badly; heals are part of the deterministic input like any other event."""

    def heal(c, ctx):
        c.call("debug_heal_cores", {})

    def chain(own: Event | None) -> Event:
        def run(c, ctx):
            heal(c, ctx)
            if own:
                own(c, ctx)

        return run

    def make() -> dict[int, Event]:
        ev = dict(events())
        for t in range(HEAL_EVERY, 40001, HEAL_EVERY):
            ev[t] = chain(ev.get(t))
        return ev

    return make


CASES: dict[str, Case] = {
    "construction": Case(
        "construction",
        "fortress",
        "survival",
        {"fog": False, "canGameOver": False, "waveSpacing": 2400, "initialWaveSpacing": 1200, "teams": TOUGH},
        "drills, conveyors (real builder construction), turrets, power, waves on fortress",
        setup_construction,
        with_heal(events_construction),
    ),
    "waves": Case(
        "waves",
        "maze",
        "survival",
        {"fog": False, "canGameOver": False, "waveSpacing": 900, "initialWaveSpacing": 600, "teams": TOUGH},
        "short wave timer on maze, defended core, own units",
        setup_waves,
        with_heal(events_waves),
    ),
    "attack": Case(
        "attack",
        "fungalPass",
        "attack",
        {
            "fog": False,
            "canGameOver": False,
            "teams": {
                "1": TOUGH["1"],
                "2": {
                    "rtsAi": True,
                    "buildAi": True,
                    "infiniteResources": True,
                    "rtsMinSquad": 3,
                    "blockHealthMultiplier": 1.0,
                },
            },
        },
        "attack map, enemy (crux) RTS + build AI, player squads sent at the enemy bases",
        setup_attack,
        with_heal(events_attack),
    ),
    "commanded": Case(
        "commanded",
        "fork",
        "survival",
        {"fog": False, "canGameOver": False, "waveSpacing": 1800, "initialWaveSpacing": 1200, "teams": TOUGH},
        "20+ commanded ground/legged/hover units, formations, ControlPathfinder, tile changes under paths",
        setup_commanded,
        with_heal(events_commanded),
        scan_radius=60,
    ),
}


# ----------------------------------------------------------------------------------------------------------------
# running


def worker(jvm_extra: str, tag: str) -> wc.WorkerClient:
    d = Path(tempfile.mkdtemp(prefix=f"mdbdet-{tag}-"))
    args = BASE_JVM + tuple(a for a in jvm_extra.split() if a)
    c = wc.WorkerClient(d, jvm_args=args, default_timeout=600.0)
    c._tmpdir = d  # type: ignore[attr-defined]
    return c


def close(c: wc.WorkerClient):
    try:
        c.close()
    finally:
        shutil.rmtree(getattr(c, "_tmpdir", "/nonexistent"), ignore_errors=True)


def rec(c, trace: list[dict[str, Any]], label: str = "") -> None:
    h = c.state_hash()
    trace.append({"tick": h["tick"], "hash": h["state_hash"], "parts": h["parts"], "label": label})


def advance(
    c, ctx, trace, ev: dict[int, Event], start: int, end: int, interval: int, after: int | None = None
):
    """Step from tick `start` to `end`, recording every `interval` ticks and running events at their ticks.
    `after`: only run events with tick > after (used when continuing from a snapshot)."""
    marks = sorted(
        {t for t in range(start - start % interval + interval, end + 1, interval)}
        | {t for t in ev if start < t <= end}
        | {end}
    )
    cur = start
    for t in marks:
        if t <= cur:
            continue
        want = t - cur
        r = c.step(want)
        cur += r["ticks"]
        if r["ticks"] < want:  # stopped early (game over)
            rec(c, trace, "stopped:" + r["reason"])
            return cur
        rec(c, trace, "")
        if t in ev and (after is None or t > after):
            ev[t](c, ctx)
            rec(c, trace, f"event@{t}")
    return cur


def start_case(c, case: Case, seed: int, trace: list[dict[str, Any]]) -> Ctx:
    c.start()
    c.load(case.map, case.mode, case.rules, seed=seed)
    rec(c, trace, "load")
    ctx = init_ctx(c, case)
    case.setup(c, ctx)
    rec(c, trace, "setup")
    return ctx


def run_fresh(case_name: str, seed: int, ticks: int, interval: int, jvm_extra: str, tag: str):
    case = CASES[case_name]
    c = worker(jvm_extra, tag)
    trace: list[dict[str, Any]] = []
    t0 = time.monotonic()
    try:
        ctx = start_case(c, case, seed, trace)
        advance(c, ctx, trace, case.events(), 0, ticks, interval)
        stats = c.call("debug_stats")
        return {"trace": trace, "wall": time.monotonic() - t0, "stats": stats, "rss": c.rss_mb()}
    finally:
        close(c)


def run_snap_source(
    case_name: str,
    seed: int,
    snap_tick: int,
    cont_ticks: int,
    interval: int,
    jvm_extra: str,
    tag: str,
    restores: int = 2,
):
    """Run to snap_tick, snapshot, continue cont_ticks (trace C), restore `restores` times in the same JVM."""
    case = CASES[case_name]
    c = worker(jvm_extra, tag)
    trace: list[dict[str, Any]] = []
    try:
        ctx = start_case(c, case, seed, trace)
        ev = case.events()
        advance(c, ctx, trace, ev, 0, snap_tick, interval)
        snap = c.snapshot()
        ctx_snap = copy.deepcopy(ctx)  # python-side scenario state at the snapshot (events keep mutating it)
        base = {"tick": snap["tick"], "hash": c.state_hash()["state_hash"]}
        cont: list[dict[str, Any]] = []
        advance(c, ctx, cont, ev, snap_tick, snap_tick + cont_ticks, interval)
        res = []
        for _ in range(restores):
            c.restore(snap)
            tr: list[dict[str, Any]] = []
            rec(c, tr, "restored")
            advance(
                c, copy.deepcopy(ctx_snap), tr, case.events(), snap_tick, snap_tick + cont_ticks, interval
            )
            res.append(tr)
        return {"snap": snap, "ctx": ctx_snap, "base": base, "cont": cont, "same": res}
    finally:
        close(c)


def run_snap_restore(
    case_name: str,
    src: dict[str, Any],
    snap_tick: int,
    cont_ticks: int,
    interval: int,
    jvm_extra: str,
    tag: str,
):
    """Fresh JVM: restore the snapshot and run cont_ticks, with the case's events after snap_tick."""
    case = CASES[case_name]
    c = worker(jvm_extra, tag)
    try:
        c.start()
        c.restore(src["snap"])  # a fresh JVM has no game; restore builds the world from the save alone
        tr: list[dict[str, Any]] = []
        rec(c, tr, "restored")
        advance(c, copy.deepcopy(src["ctx"]), tr, case.events(), snap_tick, snap_tick + cont_ticks, interval)
        return tr
    finally:
        close(c)


def diff_traces(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> dict[str, Any] | None:
    for i, (x, y) in enumerate(zip(a, b, strict=False)):
        if x["tick"] != y["tick"] or x["hash"] != y["hash"]:
            parts = [k for k in x["parts"] if x["parts"][k] != y["parts"].get(k)]
            return {"index": i, "tick": x["tick"], "label": x.get("label", ""), "parts": parts}
    if len(a) != len(b):
        return {"index": min(len(a), len(b)), "tick": -1, "label": "length", "parts": []}
    return None


def summarize(name: str, traces: list[list[dict[str, Any]]]) -> dict[str, Any]:
    """All traces against the first; pass rate = share of runs identical to the modal trace."""
    sigs = [tuple((t["tick"], t["hash"]) for t in tr) for tr in traces]
    modal, n_modal = collections.Counter(sigs).most_common(1)[0]
    base = traces[sigs.index(modal)]
    divs = []
    for i, tr in enumerate(traces):
        d = diff_traces(base, tr)
        if d:
            d["run"] = i
            divs.append(d)
    return {
        "name": name,
        "runs": len(traces),
        "identical": n_modal,
        "divergent": divs,
        "checkpoints": len(base),
        "last_tick": base[-1]["tick"],
    }


def pmap(fn, items, parallel: int):
    if parallel <= 1:
        return [fn(i) for i in items]
    with cf.ThreadPoolExecutor(max_workers=parallel) as ex:
        return list(ex.map(fn, items))


def pick_jvm(spec: str, i: int) -> str:
    """`--jvm-extra "A|B|C"`: run i uses variant i % 3 (e.g. different -XX:hashCode modes, to expose identity-hash order)."""
    opts = spec.split("|")
    return opts[i % len(opts)]


def cmd_fresh(args, case_name: str) -> dict[str, Any]:
    print(f"[fresh] {case_name}: {args.runs} runs x {args.ticks} ticks, seed {args.seed}", flush=True)
    res = pmap(
        lambda i: run_fresh(
            case_name, args.seed, args.ticks, args.interval, pick_jvm(args.jvm_extra, i), f"{case_name}{i}"
        ),
        range(args.runs),
        args.parallel,
    )
    s = summarize(f"fresh:{case_name}", [r["trace"] for r in res])
    s["wall_s"] = [round(r["wall"], 1) for r in res]
    s["first_frame_hashes"] = len({r["trace"][0]["hash"] for r in res})
    s["stats"] = res[0]["stats"]
    report(s)
    st = s["stats"]
    print(f"    distinct first-frame (right after load) hashes: {s['first_frame_hashes']}", flush=True)
    print(
        f"    scenario end state: buildings {st['buildings']}, units {st['units']}, bullets {st['bullets']}; wall {s['wall_s']}s",
        flush=True,
    )
    return s


def cmd_snap(args, case_name: str) -> list[dict[str, Any]]:
    snap_tick = args.snap_tick
    print(
        f"[snap] {case_name}: snapshot @ {snap_tick}, +{args.cont} ticks, {args.runs} fresh restores, seed {args.seed}",
        flush=True,
    )
    src = run_snap_source(
        case_name,
        args.seed,
        snap_tick,
        args.cont,
        args.interval,
        args.jvm_extra,
        f"{case_name}src",
        args.runs,
    )
    restores = pmap(
        lambda i: run_snap_restore(
            case_name, src, snap_tick, args.cont, args.interval, args.jvm_extra, f"{case_name}r{i}"
        ),
        range(args.runs),
        args.parallel,
    )
    out = []
    s = summarize(f"snap-fresh:{case_name}", restores)
    report(s)
    out.append(s)
    same = summarize(f"snap-same-jvm({args.runs} restores):{case_name}", src["same"])
    report(same)
    out.append(same)
    cross = summarize(f"snap same-JVM vs fresh-JVM:{case_name}", [src["same"][0], restores[0]])
    report(cross)
    out.append(cross)
    info = diff_traces(src["cont"], src["same"][0][1:])
    verdict = "identical" if not info else f"differs from tick {info['tick']} in {info['parts']}"
    print(f"    (info) continued original vs restored branch: {verdict}", flush=True)
    return out


def run_reload(case_name: str, seed: int, ticks: int, interval: int, jvm_extra: str, tag: str):
    """One JVM runs the case three times in a row (`load` again after each run); every pass must equal a fresh JVM's."""
    case = CASES[case_name]
    c = worker(jvm_extra, tag)
    try:
        out = []
        c.start()
        for _ in range(3):
            tr: list[dict[str, Any]] = []
            c.load(case.map, case.mode, case.rules, seed=seed)
            rec(c, tr, "load")
            ctx = init_ctx(c, case)
            case.setup(c, ctx)
            rec(c, tr, "setup")
            advance(c, ctx, tr, case.events(), 0, ticks, interval)
            out.append(tr)
        return out
    finally:
        close(c)


def cmd_reload(args, case_name: str) -> dict[str, Any]:
    ticks = min(args.ticks, 12000)
    print(
        f"[reload] {case_name}: 3 loads in one JVM vs a fresh JVM, {ticks} ticks, seed {args.seed}",
        flush=True,
    )
    fresh = run_fresh(case_name, args.seed, ticks, args.interval, args.jvm_extra, f"{case_name}rl0")["trace"]
    same = run_reload(case_name, args.seed, ticks, args.interval, args.jvm_extra, f"{case_name}rl")
    s = summarize(f"reload:{case_name}", [fresh, *same])
    report(s)
    return s


def report(s: dict[str, Any]) -> None:
    ok = s["identical"] == s["runs"]
    print(
        f"    {'PASS' if ok else 'FAIL'} {s['name']}: {s['identical']}/{s['runs']} identical, {s['checkpoints']} checkpoints to tick {s['last_tick']}",
        flush=True,
    )
    for d in s["divergent"]:
        print(
            f"      run {d['run']} diverges at checkpoint {d['index']} (tick {d['tick']}, {d['label']}): {d['parts']}",
            flush=True,
        )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["list", "fresh", "snap", "reload", "all"])
    ap.add_argument("case", nargs="?", default="all")
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--ticks", type=int, default=36000)
    ap.add_argument("--interval", type=int, default=600)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--snap-tick", type=int, default=3600)
    ap.add_argument(
        "--cont", type=int, default=18000, help="ticks to run after the snapshot (snap experiments)"
    )
    ap.add_argument("--parallel", type=int, default=1, choices=[1, 2])
    ap.add_argument(
        "--jvm-extra",
        default="",
        help='extra JVM flags, e.g. "-XX:hashCode=1"; "A|B|C" cycles variants over runs (fresh experiment)',
    )
    ap.add_argument("--json", help="write results here")
    args = ap.parse_args()

    if args.what == "list":
        for c in CASES.values():
            print(f"{c.name:13s} {c.map:12s} {c.mode:9s} {c.desc}")
        return 0
    cases = list(CASES) if args.case == "all" else [args.case]
    results: list[dict[str, Any]] = []
    t0 = time.monotonic()
    for cn in cases:
        if args.what in ("fresh", "all"):
            results.append(cmd_fresh(args, cn))
        if args.what in ("snap", "all"):
            results.extend(cmd_snap(args, cn))
        if args.what in ("reload", "all"):
            results.append(cmd_reload(args, cn))
    ok = all(r["identical"] == r["runs"] for r in results)
    print(f"{'ALL PASS' if ok else 'FAILURES'} in {time.monotonic() - t0:.0f}s", flush=True)
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
