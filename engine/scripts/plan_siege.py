#!/usr/bin/env python3
"""Offline planner for the attack reference bots (`mdb/attack_bots.py`): staged artillery sieges of the official attack maps.

Enemy turrets are static (the official maps run no buildAi), so the plan is computed once from the loaded map with the test-only
debug RPCs: each *stage* is a hover point for the builder (outside every air-capable enemy turret's range) and a cluster of artillery
sites (outside every ground-capable enemy turret's range) from which the enemy turrets in range can be shelled; the last stage of
each core reaches the core itself. Output: a Python literal for `SIEGE_PLANS` in `mdb/attack_bots.py`.

  uv run engine/scripts/plan_siege.py <map> <hail|ripple> [--n 8] [--cores nearest|x,y;x,y] [--rules JSON]
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from mdb import worker_client as wc  # noqa: E402

KINDS = {"hail": (29.4, 1), "ripple": (36.25, 3)}  # range in tiles, block size
NO_AIR = {
    "hail",
    "ripple",
    "lancer",
    "arc",
    "scorch",
    "wave",
    "tsunami",
    "parallax",
    "segment",
    "spectre-none",
}
NO_GROUND = {"scatter"}
HARMLESS = {"wave", "tsunami", "segment", "parallax", "mender", "shock-mine"}
BUILD_REACH = 24.0
SITE_MARGIN = 3.0
HOVER_MARGIN = 3.5


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("map")
    ap.add_argument("kind", choices=sorted(KINDS))
    ap.add_argument("--n", type=int, default=8)
    ap.add_argument(
        "--min-core",
        type=float,
        default=0.0,
        help="build exclusion radius around every enemy core (tiles, rules.enemyCoreBuildRadius / 8) plus a margin",
    )
    ap.add_argument("--rules", default='{"fog": false}')
    ap.add_argument(
        "--duel",
        type=int,
        default=0,
        help="enemy artillery (hail/ripple) turrets covering a site that we accept (we outnumber them)",
    )
    ap.add_argument("--tick", type=int, default=900, help="ticks to run before reading the turrets")
    a = ap.parse_args()
    reach, size = KINDS[a.kind]

    d = Path(tempfile.mkdtemp(prefix="plan-"))
    c = wc.WorkerClient(
        d, jvm_args=("-XX:+UseSerialGC", "-Xmx512m", "-Xss4m", "-Dmdb.debug.rpc=true"), default_timeout=300.0
    )
    c.start()
    try:
        c.load(a.map, "attack", json.loads(a.rules), 0)
        mi = c.call("map_info", {"overview": False})
        c.step(a.tick)
        turrets = [
            t for t in c.call("debug_turrets", {}) if t["team"] == "crux" and t["block"] not in HARMLESS
        ]
        mine = next(k for k in mi["cores"] if k["team"] == "sharded")
        my = (mine["x"], mine["y"])
        cores = sorted(
            [(k["x"], k["y"], k["block"]) for k in mi["cores"] if k["team"] == "crux"],
            key=lambda k: math.dist(my, k[:2]),
        )
        W, H = mi["width"], mi["height"]
        free: set[tuple[int, int]] = set()
        sc = c.call("debug_scan", {"cx": W // 2, "cy": H // 2, "r": max(W, H) // 2 + 1})
        free: set[tuple[int, int]] = {(e["x"], e["y"]) for e in sc["tiles"] if e["free"]}
        alive = list(turrets)
        plan: list[dict] = []
        pos = my

        def fits(x: int, y: int) -> bool:
            h = size // 2
            return all((x + i, y + j) in free for i in range(-h, h + 1) for j in range(-h, h + 1))

        def ground_safe(p, al):
            hits = [
                t
                for t in al
                if t["block"] not in NO_GROUND and math.dist(p, (t["x"], t["y"])) <= t["range"] + SITE_MARGIN
            ]
            return all(t["block"] in ("ripple", "hail") for t in hits) and len(hits) <= a.duel

        def air_safe(p, al):
            return all(
                math.dist(p, (t["x"], t["y"])) > t["range"] + HOVER_MARGIN
                for t in al
                if t["block"] not in NO_AIR
            )

        def route_to(src, dst, al, step=2):
            """A* over a coarse grid avoiding air-capable enemy turrets' ranges (+margin); returns simplified waypoints from src to dst."""
            import heapq

            air = [(t["x"], t["y"], t["range"] + 2.5) for t in al if t["block"] not in NO_AIR]

            def ok(p):
                return all(math.dist(p, (ax, ay)) > r for ax, ay, r in air)

            def seg_ok(p, q):
                n = max(1, int(math.dist(p, q) / 1.5))
                return all(
                    ok((p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n)) for i in range(n + 1)
                )

            start = (round(src[0] / step), round(src[1] / step))
            goal = (round(dst[0] / step), round(dst[1] / step))
            gw, gh = W // step + 1, H // step + 1
            openq = [(0.0, start)]
            came = {start: None}
            cost = {start: 0.0}
            while openq:
                _, cur = heapq.heappop(openq)
                if cur == goal:
                    break
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        if dx == 0 and dy == 0:
                            continue
                        nb = (cur[0] + dx, cur[1] + dy)
                        if not (0 <= nb[0] < gw and 0 <= nb[1] < gh):
                            continue
                        pt = (nb[0] * step, nb[1] * step)
                        if nb != goal and not ok(pt):
                            continue
                        nc = cost[cur] + math.hypot(dx, dy)
                        if nb not in cost or nc < cost[nb]:
                            cost[nb] = nc
                            came[nb] = cur
                            heapq.heappush(openq, (nc + math.dist(nb, goal), nb))
            if goal not in came:
                return None
            path = []
            cur = goal
            while cur is not None:
                path.append((cur[0] * step, cur[1] * step))
                cur = came[cur]
            path.reverse()
            path[0] = tuple(src)
            path[-1] = tuple(dst)
            # simplify by line of sight
            out = [path[0]]
            i = 0
            while i < len(path) - 1:
                j = len(path) - 1
                while j > i + 1 and not seg_ok(path[i], path[j]):
                    j -= 1
                out.append(path[j])
                i = j
            return out[1:]

        def find_stage(pool, final, near, goal, pos):
            pool_sorted = sorted(pool, key=lambda p: math.dist(p, goal))
            pset = set(pool)
            tried = 0
            for s0 in pool_sorted:
                if tried > 600:
                    break
                kills0 = [t for t in near if math.dist(s0, (t["x"], t["y"])) <= reach - 1.4]
                if not final and not kills0:
                    continue
                tried += 1
                picks = []
                nbrs = [(s0[0] + i, s0[1] + j) for i in range(-10, 11) for j in range(-10, 11)]
                for p in sorted(
                    (q for q in nbrs if q in pset and math.dist(q, s0) <= 10), key=lambda q: math.dist(q, s0)
                ):
                    if all(max(abs(p[0] - q[0]), abs(p[1] - q[1])) >= size + 1 for q in picks):
                        picks.append(p)
                    if len(picks) >= a.n:
                        break
                if len(picks) < min(a.n, 3):
                    continue
                kills = [t for t in near if any(math.dist(p, (t["x"], t["y"])) <= reach - 1.4 for p in picks)]
                mx = sum(p[0] for p in picks) / len(picks)
                my_ = sum(p[1] for p in picks) / len(picks)
                hv = None
                for hx in range(int(mx - BUILD_REACH), int(mx + BUILD_REACH) + 1):
                    for hy in range(int(my_ - BUILD_REACH), int(my_ + BUILD_REACH) + 1):
                        if not (0 <= hx < W and 0 <= hy < H):
                            continue
                        if any(math.dist((hx, hy), p) > BUILD_REACH for p in picks):
                            continue
                        if not air_safe((hx, hy), near):
                            continue
                        key = math.dist((hx, hy), pos)
                        if hv is None or key < hv[0]:
                            hv = (key, (hx, hy))
                if hv is None:
                    continue
                return (picks, hv[1], kills)
            return None

        for cx, cy, _cblock in cores:
            goal = (cx, cy)
            for _stage in range(60):
                near = [t for t in alive if math.dist((t["x"], t["y"]), pos) < 400]
                cand = []
                x0, x1 = (
                    int(max(2, min(pos[0], cx) - reach - 5)),
                    int(min(W - 2, max(pos[0], cx) + reach + 5)),
                )
                y0, y1 = (
                    int(max(2, min(pos[1], cy) - reach - 5)),
                    int(min(H - 2, max(pos[1], cy) + reach + 5)),
                )
                core_reach = []
                for x in range(x0, x1 + 1):
                    for y in range(y0, y1 + 1):
                        if (x, y) not in free or not fits(x, y) or not ground_safe((x, y), near):
                            continue
                        if any(math.dist((x, y), k[:2]) < a.min_core for k in cores):
                            continue
                        dd = math.dist((x, y), goal)
                        if dd <= reach - 1.5:
                            core_reach.append((x, y))
                        else:
                            cand.append((x, y))
                print(
                    f"# pool cand={len(cand)} core_reach={len(core_reach)} free={len(free)} box=({x0},{y0})-({x1},{y1})",
                    file=sys.stderr,
                )
                best = None
                final = False
                for final, pool in ((True, core_reach), (False, cand + core_reach)):
                    if not pool:
                        continue
                    best = find_stage(pool, final, near, goal, pos)
                    if best is not None:
                        break
                if best is None:
                    print(
                        f"# core {cx},{cy}: no further stage (stuck at {pos}, {len(alive)} turrets alive)",
                        file=sys.stderr,
                    )
                    break
                picks, hover, kills = best
                rt = route_to(my, hover, alive)
                plan.append(
                    {
                        "core": [cx, cy] if final else None,
                        "hover": list(hover),
                        "route": [list(map(round, w)) for w in rt] if rt else None,
                        "sites": [list(p) for p in picks],
                        "kills": sorted({(t["block"], t["x"], t["y"]) for t in kills}),
                    }
                )
                for t in kills:
                    alive.remove(t)
                pos = hover
                if final:
                    break
        # prune: a kill is only *required* if the later stages are unsafe while that turret still stands
        key_of = lambda t: (t["block"], t["x"], t["y"])  # noqa: E731
        req = [set(s_["kills"]) for s_ in plan]

        def stages_valid(from_stage: int) -> bool:
            for j in range(from_stage, len(plan)):
                gone = set().union(*req[:j]) if j else set()
                al = [t for t in turrets if key_of(t) not in gone]
                st = plan[j]
                if not all(ground_safe(tuple(p), al) for p in st["sites"]):
                    return False
                if not air_safe(tuple(st["hover"]), al):
                    return False
                if route_to(my, tuple(st["hover"]), al) is None:
                    return False
            return True

        for i in range(len(plan)):
            for k in sorted(plan[i]["kills"]):
                req[i].discard(k)
                if not stages_valid(i):
                    req[i].add(k)
        for i, st in enumerate(plan):
            st["required"] = sorted(req[i])
        for j, st in enumerate(plan):
            gone = set().union(*[req[m] for m in range(j)]) if j else set()
            al = [t for t in turrets if key_of(t) not in gone]
            rt2 = route_to(my, tuple(st["hover"]), al)
            st["route"] = [list(map(round, w)) for w in rt2] if rt2 else st["route"]
        # a stage that is not needed (nothing required, not a core stage) is dropped; the alive sets of the others do not change
        plan = [st for st in plan if st["required"] or st["core"] is not None]
        out = [
            {
                "core": s_["core"],
                "hover": s_["hover"],
                "route": s_["route"],
                "sites": s_["sites"],
                "kills": [list(k) for k in s_["required"]],
            }
            for s_ in plan
        ]
        print(json.dumps({"map": a.map, "kind": a.kind, "stages": out}, separators=(",", ":")))
        print(
            f"# {len(out)} stages; {len(alive)} of {len(turrets)} enemy turrets left alive", file=sys.stderr
        )
    finally:
        c.close()
        shutil.rmtree(d, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
