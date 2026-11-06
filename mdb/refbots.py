"""Scripted reference bots for the public development pack (spec: "Scoring and metrics": the reference is "a scripted bot
written for that scenario through the same MCP tools"; its result is the 1.0 of the scale).

Every bot talks to a ``BotIO`` (the real MCP endpoint or the game API directly) and uses only public tools. The lab and
attack bots are *layout runners*: a fixed, hand-designed list of build steps with exact coordinates for the scenario's map,
built in priority order as resources allow and re-built when destroyed. They are not clever; they are a fair, repeatable
yardstick. ``REFERENCE_BOTS`` maps scenario ids to bot functions; ``reference_bot_for`` also loads ``<root>/bots.py`` of a
private pack (a ``REFERENCE_BOTS`` dict in that file).
"""

from __future__ import annotations

import importlib.util
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .baselines import BotIO, Reply
from .baselines import reference_bot as ground_zero_bot
from .scenario import Scenario
from .scoring import block_costs

Bot = Callable[[BotIO], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class Step:
    block: str
    x: int
    y: int
    rot: int = 0
    config: Any = None


def belt(x0: int, y0: int, x1: int, y1: int, rot: int) -> list[Step]:
    """Conveyors on a straight line from (x0,y0) to (x1,y1) inclusive, all with rotation ``rot``."""
    n = max(abs(x1 - x0), abs(y1 - y0))
    dx = (x1 > x0) - (x1 < x0)
    dy = (y1 > y0) - (y1 < y0)
    return [Step("conveyor", x0 + dx * i, y0 + dy * i, rot) for i in range(n + 1)]


def _present(listing: dict[str, Any]) -> set[tuple[str, int, int]]:
    have: set[tuple[str, int, int]] = set()
    for b in listing.get("buildings", []):
        have.add((b.get("building") or b["block"], b["x"], b["y"]))
    for r in listing.get("runs", []):
        (x0, y0), (x1, y1) = r["from"], r["to"]
        n = r["n"]
        for i in range(n):
            have.add((r["block"], x0 + (x1 - x0) // max(n - 1, 1) * i, y0 + (y1 - y0) // max(n - 1, 1) * i))
    return have


def _affordable(budget: dict[str, int], cost: dict[str, int]) -> bool:
    return all(budget.get(k, 0) >= v for k, v in cost.items())


async def run_layout(
    io: BotIO,
    steps: list[Step],
    *,
    note: str = "",
    wait_ticks: int = 300,
    idle_wait: int = 1800,
    max_plans: int = 60,
    keep_back: dict[str, int] | None = None,
    until: dict[str, Any] | None = None,
    before_turn: Callable[[BotIO, dict[str, Any]], Awaitable[None]] | None = None,
    hover: tuple[int, int] | None = None,
    max_turns: int = 10_000,
) -> dict[str, Any]:
    """Build ``steps`` in order as resources allow (a step the stock cannot pay for holds back the later ones), re-building
    anything destroyed, until the episode ends. Returns the last ``wait`` result."""
    costs = block_costs()
    await io.call("get_briefing")
    if note:
        await io.call("notes_write", text=note)
    if hover is not None:
        await io.call("move_unit", x=hover[0], y=hover[1])
    last: dict[str, Any] = {}
    stuck = 0
    for _turn in range(max_turns):
        st = await io.call("get_status")
        if st.is_error:
            return st.data
        items = st.data.get("items", {})
        if before_turn is not None:
            await before_turn(io, st.data)
        pending_n = st.data.get("pending", {}).get("n", 0)
        queue_n = (st.data.get("me") or {}).get("queue_n", 0)
        bl = await io.call("list_buildings", limit=500)
        have = _present(bl.data)
        budget = {k: v - (keep_back or {}).get(k, 0) for k, v in items.items()}
        plans: list[dict[str, Any]] = []
        missing = 0
        if pending_n == 0 and queue_n < 30:
            for s in steps:
                if (s.block, s.x, s.y) in have:
                    continue
                missing += 1
                c = costs.get(s.block, {})
                if not _affordable(budget, c):
                    break  # keep the priority order: save up for this one
                for k, v in c.items():
                    budget[k] = budget.get(k, 0) - v
                p = {"block": s.block, "x": s.x, "y": s.y, "rotation": s.rot}
                if s.config is not None:
                    p["config"] = s.config
                plans.append(p)
                if len(plans) >= max_plans:
                    break
        if plans:
            me = st.data.get("me") or {}
            mx = sum(p["x"] for p in plans) / len(plans)
            my = sum(p["y"] for p in plans) / len(plans)
            if hover is None and abs(me.get("x", mx) - mx) + abs(me.get("y", my) - my) > 14:
                await io.call(
                    "move_unit", x=round(mx), y=round(my)
                )  # build range is ~28 tiles; plans wait in the queue otherwise
            r = await io.call("build", plans=plans)
            stuck = 0
            if r.is_error and r.data.get("error", {}).get("code") not in (
                None,
                "unit_dead",
                "invalid_placement",
            ):
                return r.data
        elif missing and pending_n == 0 and queue_n == 0:
            stuck += 1
        w = wait_ticks if (plans or queue_n or pending_n or missing) else idle_wait
        r = await io.call("wait", max_ticks=w, **({"until": until} if until else {}))
        if r.is_error:
            return r.data
        last = r.data
        if r.data.get("finished"):
            break
    return last


# ---------------------------------------------------------------------------------------------- lab layouts


def lab_copper_lead() -> list[Step]:
    """Core (36,28). Two belts per field (y=26 and y=31), 6 drill columns x 2 rows each, mirrored for lead."""
    L: list[Step] = []
    cols = [44, 46, 48, 50, 52, 54]

    def field(mirror: bool) -> None:
        def X(x: int) -> int:  # tile x -> mirrored tile x (1x1)
            return 72 - x if mirror else x

        def DX(x: int) -> int:  # 2x2 origin x -> mirrored origin
            return 71 - x if mirror else x

        rot_in = 0 if mirror else 2  # towards the core
        # belt A (y=26): x=55..39 then north into the core face at y=27
        L.extend(Step("conveyor", X(x), 26, rot_in) for x in range(55, 38, -1))
        ex = X(38)
        L.append(Step("conveyor", ex, 26, 1))
        L.append(Step("conveyor", ex, 27, rot_in))
        for x in cols:
            L.append(Step("mechanical-drill", DX(x), 27))
            L.append(Step("mechanical-drill", DX(x), 24))
        # belt B (y=31)
        L.extend(Step("conveyor", X(x), 31, rot_in) for x in range(55, 38, -1))
        L.append(Step("conveyor", ex, 31, 3))
        L.append(Step("conveyor", ex, 30, 3))
        L.append(Step("conveyor", ex, 29, rot_in))
        for x in cols:
            L.append(Step("mechanical-drill", DX(x), 32))
            L.append(Step("mechanical-drill", DX(x), 29))

    # copper (east) first, then lead (west): each side's belts are built before its drills would starve them
    field(False)
    field(True)
    return L


def lab_graphite() -> list[Step]:
    """Three independent lines (belt y=22/27/32): 4 coal drills -> belt -> press (47,ly) -> output belt west to the core."""
    L: list[Step] = []
    for ly in (27, 22, 32):
        L.extend(belt(57, ly, 49, ly, 2))
        for x in (54, 56):
            L.append(Step("mechanical-drill", x, ly + 1))
            L.append(Step("mechanical-drill", x, ly - 2))
        L.append(Step("graphite-press", 47, ly))
        L.extend(belt(46, ly, 40, ly, 2))
        if ly == 27:
            L.extend(belt(39, 27, 38, 27, 2))
        elif ly == 22:
            L.extend(belt(39, 22, 39, 26, 1))
        else:
            L.extend(belt(39, 32, 39, 28, 3))
    return L


def lab_silicon() -> list[Step]:
    """Smelter (46,28), coal belt from the east along y=28, sand belt from the north along x=47, two generators + battery
    at x=45 fed by a coal drill on the small patch, output along y=26 to the core."""
    L: list[Step] = []
    L.append(Step("silicon-smelter", 46, 28))
    L.append(Step("mechanical-drill", 43, 28))  # small coal patch
    L.append(Step("combustion-generator", 45, 28))
    L.append(Step("combustion-generator", 45, 29))
    L.append(Step("battery", 45, 30))
    # output first so the first silicon is delivered
    L.append(Step("conveyor", 46, 27, 3))
    L.extend(belt(46, 26, 39, 26, 2))
    L.append(Step("conveyor", 38, 26, 1))
    L.append(Step("conveyor", 38, 27, 2))
    # coal
    L.extend(belt(57, 28, 48, 28, 2))
    for x in (52, 54, 56):
        L.append(Step("mechanical-drill", x, 29))
        L.append(Step("mechanical-drill", x, 26))
    # sand
    L.extend(belt(47, 38, 47, 30, 3))
    for y in (31, 33, 35, 37):
        L.append(Step("mechanical-drill", 45, y))
        L.append(Step("mechanical-drill", 48, y))
    return L


def lab_power() -> list[Step]:
    """A drill with a combustion generator on its east side, in 3x2 cells over the coal field, nearest the core first."""
    L: list[Step] = []
    cells = [(x0, y0) for x0 in range(42, 65, 3) for y0 in range(22, 34, 2)]
    for x0, y0 in cells[:24]:
        L.append(Step("mechanical-drill", x0, y0))
        L.append(Step("combustion-generator", x0 + 2, y0))
    return L


async def _layout_bot(io: BotIO, steps: list[Step], note: str, **kw: Any) -> dict[str, Any]:
    return await run_layout(io, steps, note=note, **kw)


async def lab_copper_lead_bot(io: BotIO) -> dict[str, Any]:
    return await run_layout(
        io,
        lab_copper_lead(),
        note="plan: 2 belts per field into the core faces, 12 drills per belt, copper east, lead west",
    )


async def lab_graphite_bot(io: BotIO) -> dict[str, Any]:
    return await run_layout(
        io,
        lab_graphite(),
        note="plan: 3 lines of 4 coal drills -> belt -> graphite press -> belt to the core",
    )


async def lab_silicon_bot(io: BotIO) -> dict[str, Any]:
    return await run_layout(
        io,
        lab_silicon(),
        note="plan: smelter at 46,28; coal belt y=28; sand belt x=47; generators+battery at x=45 fed by a patch drill",
    )


async def lab_power_bot(io: BotIO) -> dict[str, Any]:
    return await run_layout(
        io, lab_power(), note="plan: coal drill + combustion generator pairs over the coal field"
    )


# ---------------------------------------------------------------------------------------------- generic survival bot


async def survival_layout(
    io: BotIO,
    *,
    drills_per_field: int = 14,
    fields: int = 3,
    routers_n: int = 7,
    walls_on: bool = False,
    wall_radii: tuple[int, ...] = (13, 14),
    hand_duos: int = 0,
    reserved: set[tuple[int, int]] | None = None,
) -> tuple[list[Step], str]:
    """Plan a copper economy with router/duo chains from the terrain around the core (``mdb/refplan.py``)."""
    from . import refplan

    info = await io.call("get_map_info")
    team_cores = info.data.get("cores") or []
    brief = await io.call("get_briefing")
    mine = [
        c
        for c in (brief.data.get("map", {}).get("cores") or team_cores)
        if c.get("team") in (None, brief.data.get("team"))
    ]
    core = mine[0]
    size = 4 if "foundation" in str(core.get("block", "")) else 3
    cx, cy = core["x"], core["y"]
    w = h = 64
    x0, y0 = max(0, cx - 32), max(0, cy - 32)
    reg = await io.call("observe_region", x=x0, y=y0, w=w, h=h, layers=["block", "ore", "floor"])
    t = refplan.parse_region(reg.data)
    taken: set[tuple[int, int]] = set(reserved or ())  # tiles other plans use
    steps: list[Step] = []
    deferred: list[Step] = []
    avoid: set[tuple[int, int]] = set()
    note = []
    for k in range(fields):
        f = refplan.plan_field(t, (cx, cy), size, "copper", taken, drills_per_field, avoid)
        if f is None:
            break
        belt_path = f["belt"] + f["path"]
        taken |= {(x, y) for x, y, _r in belt_path} | f["dtiles"]
        routers, duos = refplan.chain_on_path(t, belt_path, taken, routers=routers_n, core=(cx, cy))
        taken |= set(duos)
        rset = set(routers)
        for x, y, r in belt_path:
            steps.append(Step("router" if (x, y) in rset else "conveyor", x, y, r))
        if f["path"]:
            avoid.add((f["path"][-1][0], f["path"][-1][1]))
        for i, (dx, dy) in enumerate(f["drills"]):
            (steps if i < 6 else deferred).append(Step("mechanical-drill", dx, dy))
        for i, (dx, dy) in enumerate(duos):
            (steps if i < 4 else deferred).append(Step("duo", dx, dy, 1))
        note.append(
            f"field{k}: {len(f['drills'])} drills, belt {len(belt_path)}, routers {routers}, duos {len(duos)}"
        )
    # surplus copper: extra duos on an arc toward the enemy spawn, kept loaded by hand (the belt chains feed only a few)
    sp = brief.data.get("map", {}).get("spawns") or []
    if sp and hand_duos:
        import math

        ang0 = math.atan2(sp[0]["y"] - cy, sp[0]["x"] - cx)
        placed: list[Step] = []
        for radius in (7, 9, 11):
            for k in range(-9, 10):
                a = ang0 + k * (math.pi / 2) / 9
                px, py = round(cx + radius * math.cos(a)), round(cy + radius * math.sin(a))
                if (
                    len(placed) < hand_duos
                    and t.free(px, py, taken)
                    and all(abs(q.x - px) + abs(q.y - py) >= 3 for q in placed)
                ):
                    placed.append(Step("duo", px, py, 1))
                    taken.add((px, py))
        steps += placed
        note.append(f"hand-fed duos {len(placed)}")
    # surplus copper: two arcs of copper walls toward the enemy spawn, a few tiles beyond the router chains
    sp = brief.data.get("map", {}).get("spawns") or []
    if sp and walls_on:
        import math

        sx, sy = sp[0]["x"] - cx, sp[0]["y"] - cy
        ang0 = math.atan2(sy, sx)
        walls: list[Step] = []
        for radius in wall_radii:
            for k in range(-14, 15):
                a = ang0 + k * (math.pi / 3) / 14
                wx, wy = round(cx + radius * math.cos(a)), round(cy + radius * math.sin(a))
                if t.free(wx, wy, taken) and not any(w_.x == wx and w_.y == wy for w_ in walls):
                    walls.append(Step("copper-wall", wx, wy))
        deferred += walls
    return steps + deferred, "; ".join(note)


def survival_generic_bot(**layout_kw: Any) -> Bot:
    async def bot(io: BotIO) -> dict[str, Any]:
        steps, note = await survival_layout(io, **layout_kw)
        n_hand = layout_kw.get("hand_duos", 0)
        hand = [s for s in steps if s.block == "duo"][-n_hand:] if n_hand else []
        feeder = None
        if hand:
            info = await io.call("get_map_info")
            mine = [c for c in info.data.get("cores") or [] if c.get("team") in (None, "sharded")]
            feeder = _HandFeeder([(s.x, s.y) for s in hand], (mine[0]["x"], mine[0]["y"]))
        return await run_layout(
            io,
            steps,
            note="plan: " + note,
            wait_ticks=300,
            idle_wait=600,
            keep_back={"copper": 10},
            before_turn=feeder.feed if feeder else None,
        )

    return bot


class _HandFeeder:
    """Keeps a set of duos loaded with copper by hand: one load taken from the core, then given out. It only works while enemies are
    around (full duos refuse more) and leaves a duo alone for a while after it refused."""

    def __init__(self, sites: list[tuple[int, int]], core: tuple[int, int]):
        self.sites, self.core, self.turn = sites, core, 0
        self.skip_until: dict[tuple[int, int], int] = {}
        self.next = 0

    async def feed(self, io: BotIO, status: dict[str, Any]) -> None:
        self.turn += 1
        me = status.get("me") or {}
        if not status.get("enemies"):
            return
        if me.get("carry"):
            for _ in range(len(self.sites)):
                site = self.sites[self.next % len(self.sites)]
                self.next += 1
                if self.skip_until.get(site, 0) > self.turn:
                    continue
                r = await io.call("transfer_items", x=site[0], y=site[1], mode="give")
                if not r.is_error:
                    return
                self.skip_until[site] = self.turn + 12
        elif status.get("items", {}).get("copper", 0) > 200:
            await io.call(
                "transfer_items", x=self.core[0], y=self.core[1], mode="take", item="copper", amount=30
            )


# ---------------------------------------------------------------------------------------------- attack: hail siege


def siege_bot(
    *,
    hail_sites: list[tuple[int, int]],
    stand: tuple[int, int],
    core: tuple[int, int],
    refill_every: int = 12,
) -> Bot:
    """Build a battery of hails 27+ tiles from the enemy core (outside duo range), hover midway between the own core and the
    battery (both within item-transfer range) and hand-feed the hails graphite until the enemy core falls."""

    async def bot(io: BotIO) -> dict[str, Any]:
        await io.call("get_briefing")
        await io.call(
            "notes_write",
            text=f"plan: hails at {hail_sites[:3]}..; stand at {stand}; feed graphite from core {core}",
        )
        await io.call("move_unit", x=stand[0], y=stand[1])
        costs = block_costs()["hail"]
        fed: dict[tuple[int, int], int] = {}
        last: dict[str, Any] = {}
        for turn in range(10_000):
            st = await io.call("get_status")
            if st.is_error:
                return st.data
            items = st.data.get("items", {})
            pending_n = st.data.get("pending", {}).get("n", 0)
            bl = await io.call("list_buildings", block="hail", limit=100)
            built = {(b["x"], b["y"]) for b in bl.data.get("buildings", [])}
            for r in bl.data.get("runs", []):
                (x0, y0), (x1, y1) = r["from"], r["to"]
                n = r["n"]
                built |= {
                    (x0 + (x1 - x0) // max(n - 1, 1) * i, y0 + (y1 - y0) // max(n - 1, 1) * i)
                    for i in range(n)
                }
            plans = []
            budget = dict(items)
            if pending_n == 0:
                for x, y in hail_sites:
                    if (x, y) in built:
                        continue
                    if all(budget.get(k, 0) >= v for k, v in costs.items()):
                        for k, v in costs.items():
                            budget[k] -= v
                        plans.append({"block": "hail", "x": x, "y": y, "rotation": 0})
                        fed.pop((x, y), None)
            if plans:
                await io.call("build", plans=plans)
            # feed by hand, one hail per ~15 graphite: take a load (applied at the next wait), then give it out next turn
            carry = (st.data.get("me") or {}).get("carry")
            need = [h for h in sorted(built) if turn - fed.get(h, -999) >= refill_every]
            if carry:
                for hx, hy in need[:2]:
                    await io.call("transfer_items", x=hx, y=hy, mode="give")
                    fed[(hx, hy)] = turn
            elif need and items.get("graphite", 0) >= 30:
                await io.call("transfer_items", x=core[0], y=core[1], mode="take", item="graphite", amount=30)
            r = await io.call("wait", max_ticks=300)
            if r.is_error:
                return r.data
            last = r.data
            if r.data.get("finished"):
                break
        return last

    return bot


# ---------------------------------------------------------------------------------------------- attack: economy + siege


def coal_press_line(ly: int, *, merge: str | None) -> list[Step]:
    """One graphite line on the attack maps' coal field (x 32..43): 4 drills -> belt -> press (25,ly) -> belt west to the core
    (core at (14,28)). ``merge`` ``'up'``/``'down'`` joins the y=27 line instead of reaching the core on its own."""
    L = belt(35, ly, 27, ly, 2)
    for x in (32, 34):
        L.append(Step("mechanical-drill", x, ly + 1))
        L.append(Step("mechanical-drill", x, ly - 2))
    L.append(Step("graphite-press", 25, ly))
    L.extend(belt(24, ly, 18, ly, 2))
    if merge is None:
        L.extend(belt(17, ly, 16, ly, 2))
    elif merge == "up":
        L.extend(belt(17, ly, 17, 26, 1))
    else:
        L.extend(belt(17, ly, 17, 28, 3))
    return L


class _HailFeeder:
    """Hand-feeds graphite to hails (take a load from the core, give it out next turn), like the siege bot."""

    def __init__(self, core: tuple[int, int], refill_every: int = 6, keep_graphite: int = 0):
        self.core, self.refill_every, self.keep = core, refill_every, keep_graphite
        self.turn = 0
        self.fed: dict[tuple[int, int], int] = {}

    async def feed(self, io: BotIO, status: dict[str, Any]) -> None:
        self.turn += 1
        bl = await io.call("list_buildings", block="hail", limit=100)
        built = {(b["x"], b["y"]) for b in bl.data.get("buildings", [])}
        for r in bl.data.get("runs", []):
            (x0, y0), (x1, y1) = r["from"], r["to"]
            n = r["n"]
            built |= {
                (x0 + (x1 - x0) // max(n - 1, 1) * i, y0 + (y1 - y0) // max(n - 1, 1) * i) for i in range(n)
            }
        need = [h for h in sorted(built) if self.turn - self.fed.get(h, -999) >= self.refill_every]
        carry = (status.get("me") or {}).get("carry")
        if carry:
            for hx, hy in need[:2]:
                await io.call("transfer_items", x=hx, y=hy, mode="give")
                self.fed[(hx, hy)] = self.turn
        elif need and status.get("items", {}).get("graphite", 0) >= 30 + self.keep:
            await io.call(
                "transfer_items", x=self.core[0], y=self.core[1], mode="take", item="graphite", amount=30
            )


def fortress_bot(
    *,
    hail_sites: list[tuple[int, int]],
    hover: tuple[int, int] = (36, 28),
    core: tuple[int, int] = (14, 28),
    lines: int = 3,
    defend: bool = False,
    wait_ticks: int = 300,
) -> Bot:
    """Hard attack tier: little graphite in the loadout, so build coal -> graphite press lines first (everything is within build
    range of one hover point), a few hails from the starting graphite, more as graphite arrives, and hand-feed the hails."""

    async def bot(io: BotIO) -> dict[str, Any]:
        steps = coal_press_line(27, merge=None)
        if (
            defend
        ):  # the enemy keeps sending daggers: copper drills + router chain with duos beside the core first
            used = {
                (s.x + dx, s.y + dy)
                for s in steps
                for dx in range(2 if s.block in ("mechanical-drill", "graphite-press") else 1)
                for dy in range(2 if s.block in ("mechanical-drill", "graphite-press") else 1)
            }
            # the other lines are added below, so reserve their tiles too
            for ly, mg in ((22, "up"), (32, "down")):
                used |= {(s.x, s.y) for s in coal_press_line(ly, merge=mg) if s.block == "conveyor"}
                used |= {
                    (s.x + dx, s.y + dy)
                    for s in coal_press_line(ly, merge=mg)
                    if s.block != "conveyor"
                    for dx in (0, 1)
                    for dy in (0, 1)
                }
            guard, _note = await survival_layout(io, drills_per_field=8, fields=1, routers_n=4, reserved=used)
            steps += guard
        steps += [Step("hail", x, y) for x, y in hail_sites[:3]]
        if lines >= 2:
            steps += coal_press_line(22, merge="up")
        if lines >= 3:
            steps += coal_press_line(32, merge="down")
        steps += [Step("hail", x, y) for x, y in hail_sites[3:]]
        feeder = _HailFeeder(core)
        return await run_layout(
            io,
            steps,
            note=f"plan: {lines} coal->graphite lines, hails at {hail_sites[:3]}.., hover {hover}, hand-feed graphite",
            wait_ticks=wait_ticks,
            idle_wait=wait_ticks,
            before_turn=feeder.feed,
            hover=hover,
        )

    return bot


# ---------------------------------------------------------------------------------------------- registry

REFERENCE_BOTS: dict[str, Bot] = {
    "survival/ground-zero-15": ground_zero_bot,
    "lab/copper-lead-throughput": lab_copper_lead_bot,
    "lab/graphite-chain": lab_graphite_bot,
    "lab/silicon-power": lab_silicon_bot,
    "lab/power-grid": lab_power_bot,
    "attack/outpost": siege_bot(
        hail_sites=[(x, y) for x in (57, 58) for y in (23, 25, 27, 29, 31)], stand=(36, 28), core=(14, 28)
    ),
    "attack/stronghold": siege_bot(
        hail_sites=[(x, y) for x in (56, 57, 58) for y in (22, 24, 26, 28, 30, 32)],
        stand=(36, 28),
        core=(14, 28),
    ),
    "attack/fortress": fortress_bot(hail_sites=[(x, y) for x in (57, 58) for y in (23, 25, 27, 29, 31)]),
    "attack/legion": fortress_bot(
        hail_sites=[(x, y) for x in (57, 58) for y in (23, 25, 27, 29, 31)], defend=True, wait_ticks=120
    ),
    "survival/frozen-forest-15": survival_generic_bot(),
    "survival/craters-12": survival_generic_bot(walls_on=True, hand_duos=10),
    "survival/stained-mountains-10": survival_generic_bot(walls_on=True, hand_duos=10),
}


def reference_bot_for(scenario: Scenario) -> Bot:
    """The scenario's reference bot: the built-in registry, then ``bots.py`` next to the scenario's root (private packs)."""
    bot = REFERENCE_BOTS.get(scenario.id)
    if bot is not None:
        return bot
    if scenario.path:
        root = Path(scenario.path).resolve().parent
        for cand in (root, *root.parents[:2]):
            f = cand / "bots.py"
            if f.is_file():
                spec = importlib.util.spec_from_file_location("mdb_private_bots", f)
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    bot = getattr(mod, "REFERENCE_BOTS", {}).get(scenario.id)
                    if bot is not None:
                        return bot
    raise KeyError(f"no reference bot for scenario '{scenario.id}' (add it to mdb.refbots.REFERENCE_BOTS)")


__all__ = ["REFERENCE_BOTS", "Reply", "Step", "reference_bot_for", "run_layout"]
