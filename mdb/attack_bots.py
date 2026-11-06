"""Reference bots for the official-map attack scenarios (`attack/fungal-pass`, ...).

One strategy, parameterised per map by a *siege plan* (computed offline by `engine/scripts/plan_siege.py`, pasted into
``SIEGE_PLANS``): the enemy bases are ringed by turrets whose ranges overlap, so the builder (a flying unit that anti-air turrets
shoot down within seconds) and the artillery both have to stay outside every threatening turret's range. A plan is a list of
*stages*; each stage names a hover point for the builder (outside all air-capable enemy turrets) and a few sites for ripples/hails
(outside all ground-capable enemy turrets) from which the enemy turrets in range are shelled; the last stage of a core reaches the core.
The bot builds the artillery of a stage, hand-feeds it graphite from the own core (take a load, fly to the hover point, give), waits
until the stage's targets are gone, takes the artillery down for a part refund and moves to the next stage. It uses only public tools.
"""

from __future__ import annotations

from typing import Any

from .baselines import BotIO
from .refbots import Bot, _present
from .scoring import block_costs

# map key -> {"kind": turret block, "stages": [...]} (engine/scripts/plan_siege.py output; regenerate after editing a scenario's rules)
SIEGE_PLANS: dict[str, dict[str, Any]] = {
    "frontier": {
        "kind": "ripple",
        "stages": [
            {
                "core": None,
                "hover": [231, 19],
                "route": None,
                "sites": [[225, 35], [224, 39], [220, 39], [217, 35]],
                "kills": [
                    ["arc", 215, 65],
                    ["arc", 215, 71],
                    ["scatter", 192, 29],
                    ["scatter", 195, 29],
                    ["scatter", 198, 29],
                    ["scatter", 201, 29],
                    ["scatter", 229, 50],
                    ["scatter", 231, 53],
                    ["scatter", 231, 56],
                    ["scatter", 231, 59],
                    ["scatter", 231, 62],
                ],
            },
            {
                "core": [205, 71],
                "hover": [228, 27],
                "route": [[100, 78], [100, 68], [106, 58], [114, 50], [152, 22], [172, 20], [228, 27]],
                "sites": [[222, 50], [222, 46], [226, 50], [222, 42]],
                "kills": [],
            },
        ],
    },
    "fungalPass": {
        "kind": "ripple",
        "stages": [
            {
                "core": [77, 125],
                "hover": [128, 117],
                "route": [[130, 88], [134, 104], [128, 117]],
                "sites": [[106, 124], [110, 125], [108, 129]],
                "kills": [["duo", 108, 101], ["duo", 110, 101], ["scatter", 94, 125]],
            },
            {
                "core": None,
                "hover": [74, 234],
                "route": [
                    [20, 90],
                    [16, 132],
                    [12, 182],
                    [36, 228],
                    [44, 236],
                    [56, 238],
                    [66, 238],
                    [74, 234],
                ],
                "sites": [[89, 221], [85, 220], [87, 216], [83, 216]],
                "kills": [["hail", 122, 212], ["scatter", 95, 211], ["scatter", 97, 209]],
            },
            {
                "core": None,
                "hover": [76, 231],
                "route": [
                    [20, 90],
                    [16, 132],
                    [12, 182],
                    [36, 228],
                    [44, 236],
                    [56, 238],
                    [66, 238],
                    [76, 231],
                ],
                "sites": [[91, 214], [87, 214], [87, 210], [87, 218]],
                "kills": [
                    ["duo", 117, 198],
                    ["duo", 119, 198],
                    ["duo", 121, 198],
                    ["duo", 121, 201],
                    ["duo", 123, 201],
                    ["hail", 124, 212],
                ],
            },
            {
                "core": [130, 205],
                "hover": [87, 220],
                "route": [[120, 118], [116, 160], [87, 220]],
                "sites": [[103, 203], [100, 207], [102, 211]],
                "kills": [],
            },
        ],
    },
}


async def _enemy_alive(io: BotIO, targets: list[list[Any]]) -> set[tuple[str, int, int]]:
    """Which of the (block, x, y) targets still stand (public ``list_buildings team=enemy``)."""
    alive: set[tuple[str, int, int]] = set()
    for blk in sorted({t[0] for t in targets}):
        r = await io.call("list_buildings", team="enemy", block=blk, limit=500)
        have = _present(r.data)
        alive |= {
            (b, x, y) for (b, x, y) in have if any(b == t[0] and x == t[1] and y == t[2] for t in targets)
        }
    return alive


async def _core_alive(io: BotIO, xy: list[int]) -> bool:
    for blk in ("core-shard", "core-foundation", "core-nucleus"):
        r = await io.call("list_buildings", team="enemy", block=blk, limit=50)
        if any(x == xy[0] and y == xy[1] for (_b, x, y) in _present(r.data)):
            return True
    return False


async def _enemies_near(io: BotIO, x: float, y: float, radius: int = 16) -> bool:
    r = await io.call(
        "list_units", team="enemy", near={"x": round(x), "y": round(y)}, radius=radius, detail="count"
    )
    return bool(r.data.get("total") or r.data.get("n") or r.data.get("units"))


async def _fly(io: BotIO, pts: list[list[int]], here: tuple[float, float]) -> tuple[float, float]:
    """Fly the builder through waypoints (one wait per leg: a new move_unit replaces the previous target at once). Waits while enemy
    units (wave daggers shoot flyers) stand at or near the next waypoint."""
    for x, y in pts:
        me = ((await io.call("get_status")).data.get("me")) or {}
        if "x" in me:
            here = (float(me["x"]), float(me["y"]))
        mid = ((here[0] + x) / 2, (here[1] + y) / 2)
        for _ in range(12):
            if not (await _enemies_near(io, x, y) or await _enemies_near(io, mid[0], mid[1], 12)):
                break
            r = await io.call("wait", max_ticks=240)
            if r.is_error or r.data.get("finished"):
                raise _Finished(r.data)
        d = ((x - here[0]) ** 2 + (y - here[1]) ** 2) ** 0.5
        await io.call("move_unit", x=x, y=y)
        r = await io.call("wait", max_ticks=max(40, int(d * 4.4) + 20))
        if r.is_error or r.data.get("finished"):
            raise _Finished(r.data)
        here = (x, y)
    return here


class _Finished(Exception):
    def __init__(self, data: dict[str, Any]):
        self.data = data


def staged_siege_bot(
    key: str,
    *,
    own_core: tuple[int, int],
    guard: list[tuple[str, int, int]] | None = None,
    ammo: str = "graphite",
    load: int = 45,
    stage_turns: int = 120,
    refund_pause: int = 240,
) -> Bot:
    async def bot(io: BotIO) -> dict[str, Any]:
        plan = SIEGE_PLANS[key]
        kind = plan["kind"]
        cost = block_costs().get(kind, {})
        await io.call("get_briefing")
        await io.call(
            "notes_write",
            text=f"plan: {len(plan['stages'])} stages of {kind} sieges; feed {ammo} from core {own_core}",
        )
        here: tuple[float, float] = (float(own_core[0]), float(own_core[1]))
        last: dict[str, Any] = {}
        try:
            # waves keep coming from the enemy cores: a few hand-fed duos north of the core
            if guard:
                await io.call(
                    "build", plans=[{"block": b, "x": x, "y": y, "rotation": 1} for b, x, y in guard]
                )
                for _ in range(8):
                    await io.call("wait", max_ticks=300)
                    pend = (await io.call("get_status")).data.get("pending", {}).get("n", 0)
                    q = (((await io.call("get_status")).data.get("me")) or {}).get("queue_n", 0)
                    if not pend and not q:
                        break
                for _ in range(len(guard) * 2):
                    got = await io.call(
                        "transfer_items", x=own_core[0], y=own_core[1], mode="take", item=ammo, amount=load
                    )
                    if got.is_error:
                        break
                    for _b, gx, gy in guard:
                        await io.call("transfer_items", x=gx, y=gy, mode="give")
                    await io.call("wait", max_ticks=400)
                    full = True
                    for _b, gx, gy in guard:
                        sense = (await io.call("inspect", x=gx, y=gy)).data.get("sense", {})
                        full = full and sense.get("ammo", 0) >= 0.7 * max(sense.get("ammoCapacity", 30), 1)
                    if full:
                        break
            for si, stage in enumerate(plan["stages"]):
                hx, hy = stage["hover"]
                route = stage["route"] or [[hx, hy]]
                sites = [tuple(s) for s in stage["sites"]]
                # to the core (if not there), then along the safe route to the hover point
                if si > 0:
                    prev = plan["stages"][si - 1]
                    back = list(reversed((prev["route"] or [])[:-1])) + [list(own_core)]
                    here = await _fly(io, back, here)
                here = await _fly(io, route, here)
                build_fail = 0
                for _turn in range(stage_turns):
                    st = await io.call("get_status")
                    if st.is_error:
                        return st.data
                    items = st.data.get("items", {})
                    bl = await io.call("list_buildings", block=kind, limit=200)
                    built = {(x, y) for (_b, x, y) in _present(bl.data)}
                    missing = [s for s in sites if s not in built]
                    pending_n = st.data.get("pending", {}).get("n", 0)
                    queue_n = (st.data.get("me") or {}).get("queue_n", 0)
                    done = (
                        not await _core_alive(io, stage["core"])
                        if stage.get("core")
                        else not await _enemy_alive(io, stage["kills"])
                    )
                    if done:
                        break
                    budget = dict(items)
                    plans = []
                    if missing and pending_n == 0 and queue_n == 0:
                        for sx, sy in missing:
                            if all(budget.get(k, 0) >= v for k, v in cost.items()):
                                for k, v in cost.items():
                                    budget[k] = budget.get(k, 0) - v
                                plans.append({"block": kind, "x": sx, "y": sy, "rotation": 0})
                    if plans:
                        br = await io.call("build", plans=plans)
                        build_fail = build_fail + 1 if br.is_error else 0
                        if build_fail >= 6:
                            break  # the plan does not fit this scenario (rules changed?): give up this stage
                    needy = []
                    for sx, sy in sorted(built & set(sites)):
                        ins = await io.call("inspect", x=sx, y=sy)
                        sense = ins.data.get("sense", {})
                        if sense.get("ammo", 0) < 0.5 * max(sense.get("ammoCapacity", 30), 1):
                            needy.append((sx, sy))
                    if needy and not (plans or queue_n or pending_n) and items.get(ammo, 0) >= load:
                        # fly home along the safe route, take a load, fly back and hand it out
                        here = await _fly(
                            io, list(reversed(route[:-1])) + [[own_core[0], own_core[1] + 3]], here
                        )
                        await io.call(
                            "transfer_items",
                            x=own_core[0],
                            y=own_core[1],
                            mode="take",
                            item=ammo,
                            amount=load,
                        )
                        await io.call("wait", max_ticks=60)
                        here = await _fly(io, route, here)
                        for nx, ny in needy[:3]:
                            await io.call("transfer_items", x=nx, y=ny, mode="give")
                        w = 400
                    else:
                        w = 300 if (plans or missing or queue_n or pending_n) else 600
                    r = await io.call("wait", max_ticks=w)
                    if r.is_error:
                        return r.data
                    last = r.data
                    if r.data.get("finished"):
                        return last
                if si + 1 < len(plan["stages"]):
                    xs = [s[0] for s in sites]
                    ys = [s[1] for s in sites]
                    await io.call("deconstruct", x=min(xs) - 2, y=min(ys) - 2, x2=max(xs) + 2, y2=max(ys) + 2)
                    for _ in range(12):
                        r = await io.call("wait", max_ticks=refund_pause)
                        last = r.data
                        if r.data.get("finished"):
                            return last
                        me = ((await io.call("get_status")).data.get("me")) or {}
                        if not me.get("queue_n"):
                            break
            for _ in range(200):
                r = await io.call("wait", max_ticks=1800)
                last = r.data
                if r.is_error or r.data.get("finished"):
                    break
        except _Finished as e:
            return e.data
        return last

    return bot


REFERENCE_BOTS: dict[str, Bot] = {
    "attack/fungal-pass": staged_siege_bot(
        "fungalPass",
        own_core=(66, 22),
        guard=[
            ("duo", 65, 37),
            ("duo", 67, 37),
            ("duo", 69, 37),
            ("duo", 71, 37),
            ("ripple", 58, 44),
            ("ripple", 74, 44),
        ],
    ),
}
