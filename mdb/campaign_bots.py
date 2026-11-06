"""Scripted reference bot for campaign chapter 1 (``campaign/ch1-ground-zero``): mine copper by hand, research the basics,
build the ground-zero drill/router/duo layout, hold ten waves, research junction and router, collect the core cost of a
launch and launch to Frozen Forest. Only public tools. ``REFERENCE_BOTS`` is picked up through ``scenarios/bots.py``.
"""

from __future__ import annotations

from typing import Any

from .baselines import COST, BotIO, _present, ground_zero_layout

COPPER = (131, 48)  # 7.3 tiles from the core: minable without moving
LEAD = (111, 44)  # centre of the lead cluster 15 tiles from the core
LEAD_STAND = (117, 46)  # 7 tiles from LEAD; the core is 14 tiles away, inside the 27-tile transfer range
SCATTER = (126, 59)
RESEARCH_ORDER = ["mechanical-drill", "conveyor", "duo", "copper-wall", "junction", "router"]
LAUNCH_COPPER, LAUNCH_LEAD = 1000, 800  # core-shard cost; the loadout is whatever else the core holds
BASIC = ("mechanical-drill", "conveyor", "duo", "copper-wall", "router", "scatter")


def lead_line() -> list[tuple[str, str, int, int, int]]:
    """Two drills on the west lead field and a belt to the core's west face (the tutorial wants lead delivered by belt)."""
    L: list[tuple[str, str, int, int, int]] = []
    L.append(("lead", "mechanical-drill", 108, 48, 0))
    L.append(("lead", "mechanical-drill", 110, 48, 0))
    for x in range(108, 125):
        L.append(("lead", "conveyor", x, 50, 0))
    for y in range(50, 55):
        L.append(("lead", "conveyor", 125, y, 1))
    for x in (125, 126, 127):
        L.append(("lead", "conveyor", x, 55, 0))
    return L


def build_layout() -> list[tuple[str, str, int, int, int]]:
    base = ground_zero_layout()
    k = max(i for i, row in enumerate(base) if row[0] == "eco") + 1
    return base[:k] + lead_line() + base[k:]


def _objective_text(st: dict[str, Any]) -> str:
    return " ".join(str(o.get("untrusted_text", "")) for o in st.get("objectives") or [])


async def ch1_bot(io: BotIO, max_turns: int = 3000, log: Any = None) -> dict[str, Any]:
    """Follows the Ground Zero tutorial objectives while building the usual drill / router / duo layout."""
    await io.call("get_briefing")
    await io.call(
        "notes_write",
        text="plan: hand-mine copper, research drill/conveyor/duo/wall/junction/router, build the layout, lead by hand when the objective asks, scatter + hand-fed ammo, hold 10 waves, launch to frozenForest",
    )
    layout = build_layout()
    researched: set[str] = set()
    where = "core"  # core: mining copper next to the core; lead: standing at the lead ore
    fed = 0
    last: dict[str, Any] = {}
    r = await io.call("mine", x=COPPER[0], y=COPPER[1])
    for _turn in range(max_turns):
        st = await io.call("get_status", full=True)
        if st.is_error:
            return st.data
        items = st.data.get("items", {})
        copper, lead = items.get("copper", 0), items.get("lead", 0)
        obj = _objective_text(st.data)
        ov = (await io.call("campaign_overview")).data
        captured = "groundZero" in (ov.get("presets") or {}).get("captured", [])

        for node in RESEARCH_ORDER:
            if node in researched:
                continue
            rr = await io.call("research", node=node)
            if rr.is_error and rr.data.get("error", {}).get("code") == "already_researched":
                researched.add(node)
            elif rr.is_error or not rr.data.get("unlocked"):
                break
            else:
                researched.add(node)
        if "scatter" not in researched and lead >= 70 and copper >= 120 and "duo" in researched:
            rr = await io.call("research", node="scatter")
            if not rr.is_error and rr.data.get("unlocked"):
                researched.add("scatter")

        # where to stand: lead is wanted while the tutorial asks for it, for the scatter, and for the launch
        want_lead = (captured and lead < LAUNCH_LEAD + 60) or (
            "scatter" not in researched and lead < 110 and "Scatter" in obj
        )
        if want_lead and where == "core":
            await io.call("move_unit", x=LEAD_STAND[0], y=LEAD_STAND[1])
            await io.call("wait", max_ticks=200)
            rr = await io.call("mine", x=LEAD[0], y=LEAD[1])
            where = "lead"
        elif not want_lead and where == "lead":
            await io.call("move_unit", x=129, y=53)
            await io.call("wait", max_ticks=200)
            await io.call("mine", x=COPPER[0], y=COPPER[1])
            where = "core"

        if captured and where == "core" and lead >= LAUNCH_LEAD + 60 and copper >= LAUNCH_COPPER + 100:
            rr = await io.call("launch", sector="frozenForest")
            if not rr.is_error:
                last = rr.data
                break
        plans: list[dict[str, Any]] = []
        if where == "core" and not captured:
            pending_n = st.data.get("pending", {}).get("n", 0)
            queue_n = (st.data.get("me") or {}).get("queue_n", 0)
            if (
                {"mechanical-drill", "conveyor"} <= researched
                and pending_n == 0
                and queue_n < 25
                and copper > 25
            ):
                bl = await io.call("list_buildings", limit=500)
                have = _present(bl.data)
                budget = copper - 15
                for _grp, block, x, y, rot in layout:
                    if (block, x, y) in have:
                        continue
                    if block not in researched:
                        continue
                    c = COST[block]
                    if c > budget:
                        if block in ("duo", "mechanical-drill"):
                            break
                        continue
                    budget -= c
                    plans.append({"block": block, "x": x, "y": y, "rotation": rot})
                    if len(plans) >= 60:
                        break
                if (
                    "scatter" in researched
                    and copper - sum(COST[p["block"]] for p in plans) > 120
                    and not any(b.get("block") == "scatter" for b in bl.data.get("buildings", []))
                ):
                    plans.append({"block": "scatter", "x": SCATTER[0], "y": SCATTER[1], "rotation": 0})
        if plans:
            await io.call("build", plans=plans)
        # hand-feed the scatter with lead (the tutorial's "Supply Turret"): take now, give next turn
        if "scatter" in researched and where == "core" and fed < 12:
            bl = await io.call("list_buildings", block="scatter")
            if bl.data.get("buildings"):
                carry = (st.data.get("me") or {}).get("carry")
                if carry and "lead" in str(carry):
                    await io.call("transfer_items", x=SCATTER[0], y=SCATTER[1], mode="give")
                    fed += 1
                elif lead >= 40:
                    await io.call("transfer_items", x=129, y=55, mode="take", item="lead", amount=30)
        wait = 300 if (plans or "mechanical-drill" not in researched) else 600
        r = await io.call("wait", max_ticks=wait, until={"core_damaged": True})
        if log:
            log(_turn, r.text[:200], obj[:80])
        if r.is_error:
            return r.data
        last = r.data
        if r.data.get("finished"):
            break
    return last


REFERENCE_BOTS = {"campaign/ch1-ground-zero": ch1_bot}
