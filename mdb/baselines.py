"""Scripted baselines that play through the same tools as an LLM: the idle agent and the ground-zero reference bot
(the other scenarios' reference bots are in ``mdb/refbots.py``; ``mdb baseline generate`` writes ``baselines.json``).

Both bots talk to a :class:`BotIO`, so they run over the real MCP endpoint (``McpIO``, used by ``mdb baseline`` and
the integration tests) or straight against the game API (``DirectIO``, fast unit tests).
"""

from __future__ import annotations

import asyncio
import json
import statistics
import sys
from dataclasses import dataclass
from typing import Any, Protocol

import anyio


@dataclass
class Reply:
    data: dict[str, Any]
    text: str
    is_error: bool = False


class BotIO(Protocol):
    async def call(self, name: str, **args: Any) -> Reply: ...


class DirectIO:
    """Calls the game API in-process (no MCP transport)."""

    def __init__(self, manager: Any, token: str):
        self.manager, self.token = manager, token

    async def call(self, name: str, **args: Any) -> Reply:
        r = await anyio.to_thread.run_sync(self.manager.call, self.token, name, args)
        return Reply(r.data, r.text, r.is_error)


class McpIO:
    """Calls an MCP client session (Streamable HTTP)."""

    def __init__(self, client: Any):
        self.client = client

    async def call(self, name: str, **args: Any) -> Reply:
        r = await self.client.call_tool(name, args)
        text = "\n".join(c.text for c in r.content if getattr(c, "type", "") == "text")
        return Reply(r.structured_content or {}, text, bool(r.is_error))


# ---------------------------------------------------------------------------------------------- idle


async def idle_bot(io: BotIO, wait_ticks: int = 3600, max_turns: int = 10_000) -> dict[str, Any]:
    """Only calls ``wait``."""
    await io.call("get_briefing")
    last: dict[str, Any] = {}
    for _ in range(max_turns):
        r = await io.call("wait", max_ticks=wait_ticks)
        if r.is_error or r.data.get("finished"):
            last = r.data
            break
    return last


# ---------------------------------------------------------------------------------------------- reference bot (ground-zero)

COST = {"mechanical-drill": 12, "conveyor": 1, "router": 3, "duo": 35, "copper-wall": 6}


def ground_zero_layout() -> list[tuple[str, str, int, int, int]]:
    """Desired buildings in priority order: (group, block, x, y, rotation).

    Copper ore lies just south of the core (x 123..138, y 44..53). Line A (x=129) carries 6 drills' output into the core.
    Line B (x=134) carries 5 drills' output north past the core to a router chain; every router feeds two duos beside it
    and passes the rest on, so the turrets refill from the drills without any unit work. Walls screen the chain.
    """
    L: list[tuple[str, str, int, int, int]] = []
    for y in range(44, 54):
        # routers at y=50 and y=52 also feed the duos beside them, which cover the core
        L.append(("eco", "router" if y in (50, 52) else "conveyor", 129, y, 1))
    for y in (44, 46, 48):
        L.append(("eco", "mechanical-drill", 127, y, 0))
        L.append(("eco", "mechanical-drill", 130, y, 0))
    for y in range(46, 63):
        L.append(("feed", "conveyor", 134, y, 1))
    for x, y in ((132, 46), (135, 46), (132, 48), (135, 48), (135, 50)):
        L.append(("feed", "mechanical-drill", x, y, 0))
    # router chain north of the core: a router every 2 tiles, two duos beside each, a duo at the end
    ys = list(range(63, 76, 2))
    for i, y in enumerate(ys):
        L.append(("chain", "router", 134, y, 0))
        if i < len(ys) - 1:
            L.append(("chain", "conveyor", 134, y + 1, 1))
        if i < 4:
            L.append(("duo", "duo", 133, y, 1))
            L.append(("duo", "duo", 135, y, 1))
    # duos beside the line-A routers and next to the line-A drills guard the core
    for x, y in ((128, 50), (130, 50), (128, 52), (130, 52), (126, 44), (126, 46), (126, 48), (132, 44)):
        L.append(("guard", "duo", x, y, 1))
    for y in ys[4:]:
        L.append(("duo2", "duo", 133, y, 1))
        L.append(("duo2", "duo", 135, y, 1))
    L.append(("duo2", "duo", 134, 76, 1))
    # the opening at the top of the playable area is 29 tiles wide at y=78 (y=79 is `darkness`): a full wall makes the ground units stop and shoot it
    for y, x0, x1 in ((78, 114, 142), (77, 113, 143)):
        for x in range(x0, x1 + 1):
            L.append(("wall", "copper-wall", x, y, 0))
    return L


def _present(buildings: dict[str, Any]) -> set[tuple[str, int, int]]:
    have: set[tuple[str, int, int]] = set()
    for b in buildings.get("buildings", []):
        have.add((b.get("building") or b["block"], b["x"], b["y"]))
    for r in buildings.get("runs", []):
        (x0, y0), (x1, y1) = r["from"], r["to"]
        for i in range(r["n"]):
            have.add(
                (
                    r["block"],
                    x0 + (x1 - x0) // max(r["n"] - 1, 1) * i,
                    y0 + (y1 - y0) // max(r["n"] - 1, 1) * i,
                )
            )
    return have


async def reference_bot(io: BotIO, max_turns: int = 10_000) -> dict[str, Any]:
    """Builds the layout from ``ground_zero_layout`` as copper allows and rebuilds what enemies destroy."""
    await io.call("get_briefing")
    await io.call(
        "notes_write",
        text="plan: drills x=127/130 -> conveyor x=129 -> core; drills -> conveyor x=134 -> routers+duos at y=63..73; walls y=77",
    )
    layout = ground_zero_layout()
    last: dict[str, Any] = {}
    for _turn in range(max_turns):
        st = await io.call("get_status")
        if st.is_error:
            return st.data
        copper = st.data.get("items", {}).get("copper", 0)
        bl = await io.call("list_buildings", limit=500)
        have = _present(bl.data)
        pending_n = st.data.get("pending", {}).get("n", 0)
        queue_n = (st.data.get("me") or {}).get("queue_n", 0)
        budget = copper - 20
        plans: list[dict[str, Any]] = []
        if pending_n == 0 and queue_n < 25:
            for _grp, block, x, y, rot in layout:
                if (block, x, y) in have:
                    continue
                c = COST[block]
                if c > budget:
                    if block in ("duo", "mechanical-drill"):
                        break  # keep the priority order: save up for this one
                    continue
                budget -= c
                plans.append({"block": block, "x": x, "y": y, "rotation": rot})
                if len(plans) >= 60:
                    break
        if plans:
            await io.call("build", plans=plans)
        tick = st.data.get("tick", 0)
        wait = 300 if (plans or tick < 9000) else 600
        r = await io.call("wait", max_ticks=wait, until={"core_damaged": True})
        if r.is_error:
            return r.data
        last = r.data
        if r.data.get("finished"):
            break
    return last


# ---------------------------------------------------------------------------------------------- runner


async def play(url: str, token: str, bot: Any) -> dict[str, Any]:
    """Run ``bot`` (``"idle"`` or an async function ``bot(io)``) against an MCP endpoint."""
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=httpx2.Timeout(600))
    async with Client(streamable_http_client(url, http_client=http)) as client:
        io = McpIO(client)
        if bot == "idle":
            return await idle_bot(io)
        return await (reference_bot if bot == "reference" else bot)(io)


def run_scenario_bot(mgr: Any, svc: Any, scenario: Any, seed: int, kind: str) -> Any:
    """One episode of the idle or reference bot through the real MCP endpoint; returns the finished episode."""
    if kind == "idle":
        bot: Any = "idle"
    else:
        from .refbots import reference_bot_for

        bot = reference_bot_for(scenario)
    ep = mgr.create(scenario, seed, extra_info={"bot": kind})
    asyncio.run(play(svc.agent_url, ep.slots[0].token, bot))
    if not ep.finished:
        ep.abort("bot_done")
    return ep


def _sha(*parts: bytes) -> str:
    import hashlib

    h = hashlib.sha256()
    for p in parts:
        h.update(p)
    return h.hexdigest()[:16]


def scenario_fingerprint(scenario: Any) -> str:
    """Hash of the scenario file and its map: a baseline is stale when this changes."""
    from pathlib import Path

    parts = [Path(scenario.path).read_bytes()] if scenario.path else [b""]
    if scenario.map_file:
        parts.append(Path(scenario.map_file).read_bytes())
    return _sha(*parts)


def run_baseline_cli(args: Any) -> int:
    from .manager import EpisodeManager
    from .scenario import load_scenario
    from .server import Service

    if args.bot == "generate":
        return generate_baselines(args)
    seeds = [int(s) for s in str(args.seeds).split(",") if s != ""]
    mgr = EpisodeManager(args.runs, max_active=max(1, args.max_episodes))
    svc = Service(mgr, port=_free_port(), operator_port=_free_port())
    svc.start_in_thread()
    scenario = load_scenario(args.scenario)
    raws: list[float] = []
    try:
        for seed in seeds:
            ep = run_scenario_bot(mgr, svc, scenario, seed, args.bot)
            res = ep.result or {}
            sc = res.get("score", {})
            raws.append(sc.get("raw", 0))
            print(
                f"{args.bot} seed {seed}: {sc.get('metric')} {sc.get('raw')} (target {sc.get('target')}) "
                f"normalized {sc.get('normalized')} reason {res.get('finish_reason')} "
                f"turns {res.get('efficiency', {}).get('turns')} ticks {res.get('efficiency', {}).get('game_ticks')} "
                f"wall {res.get('efficiency', {}).get('wall_clock_seconds')}s "
                f"ties {json.dumps(sc.get('tie_breaks'))} -> {ep.run_dir}"
            )
            sys.stdout.flush()
    finally:
        svc.stop()
    if raws:
        print(f"{args.bot} mean {statistics.mean(raws):.3f} over seeds {seeds}: {json.dumps(raws)}")
    return 0


def generate_baselines(args: Any) -> int:
    """Run the idle and reference bots over seeds for each scenario and merge the means into the scenario root's
    ``baselines.json`` (never hand-typed; includes a fingerprint so a changed scenario or map is flagged as stale)."""
    import time
    from pathlib import Path

    from .manager import EpisodeManager
    from .run import load_set
    from .scenario import BASELINES_FILE, load_baselines, load_scenario
    from .server import Service

    ids: list[str] = []
    if args.set:
        ids += [e.scenario for e in load_set(args.set).entries]
    if args.scenarios:
        ids += [x for x in str(args.scenarios).split(",") if x]
    if not ids:
        print("give --set or --scenarios", file=sys.stderr)
        return 2
    seeds = [int(s) for s in str(args.seeds).split(",") if s != ""]
    bots = [b for b in str(args.bots).split(",") if b]
    mgr = EpisodeManager(args.runs, max_active=max(1, args.max_episodes))
    svc = Service(mgr, port=_free_port(), operator_port=_free_port())
    svc.start_in_thread()
    try:
        for sid in dict.fromkeys(ids):
            scenario = load_scenario(sid)
            root = Path(scenario.path).parents[sid.count("/")]
            table = load_baselines(root)
            entry: dict[str, Any] = {}
            for kind in bots:
                raws, eps = [], []
                for seed in seeds:
                    ep = run_scenario_bot(mgr, svc, scenario, seed, kind)
                    sc = (ep.result or {}).get("score", {})
                    raws.append(sc.get("raw", 0))
                    eps.append(ep.id)
                    print(f"{sid} {kind} seed {seed}: raw {sc.get('raw')}")
                    sys.stdout.flush()
                entry[kind] = {
                    "seeds": seeds,
                    "raw": raws,
                    "mean": round(statistics.mean(raws), 4),
                    "episodes": eps,
                }
            old = table.get(sid, {})
            old.update(entry)
            old["fingerprint"] = scenario_fingerprint(scenario)
            old["generated"] = time.strftime("%Y-%m-%d")
            table[sid] = old
            (root / BASELINES_FILE).write_text(json.dumps(dict(sorted(table.items())), indent=1) + "\n")
            print(
                f"{sid}: idle {old.get('idle', {}).get('mean')} reference {old.get('reference', {}).get('mean')} -> {root / BASELINES_FILE}"
            )
    finally:
        svc.stop()
    return 0


def _free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
