"""Tool registry: names, short descriptions, input and output JSON schemas.

The MCP adapter lists these and forwards calls; the game API service implements them. Keep descriptions short and
precise (agent-friendly MCP principle in AGENTS.md); long material lives in ``api_manual``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def _s(desc: str = "", **kw: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"type": "string"}
    if desc:
        d["description"] = desc
    d.update(kw)
    return d


def _i(desc: str = "", **kw: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"type": "integer"}
    if desc:
        d["description"] = desc
    d.update(kw)
    return d


def _n(desc: str = "") -> dict[str, Any]:
    d: dict[str, Any] = {"type": "number"}
    if desc:
        d["description"] = desc
    return d


def _b(desc: str = "") -> dict[str, Any]:
    d: dict[str, Any] = {"type": "boolean"}
    if desc:
        d["description"] = desc
    return d


def _arr(items: dict[str, Any], desc: str = "", **kw: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"type": "array", "items": items}
    if desc:
        d["description"] = desc
    d.update(kw)
    return d


def _obj(
    props: dict[str, Any] | None = None,
    required: list[str] | None = None,
    desc: str = "",
    extra: bool = False,
) -> dict[str, Any]:
    d: dict[str, Any] = {"type": "object", "properties": props or {}}
    if required:
        d["required"] = required
    if desc:
        d["description"] = desc
    d["additionalProperties"] = extra
    return d


# A tile point is accepted as {x, y} or [x, y].
POINT = {
    "description": "Tile {x,y} or [x,y]",
    "oneOf": [
        _obj({"x": _i(), "y": _i()}, ["x", "y"]),
        _arr(_i(), minItems=2, maxItems=2),
    ],
}
ROT = _i("0=+x (east), 1=+y (north), 2=-x, 3=-y", minimum=0, maximum=3)
X = _i("tile x")
Y = _i("tile y")
CONFIG = {
    "description": "Block config: item/liquid/unit name, bool, {x,y} target, list of {x,y}, or null to clear"
}
UNITS = _arr(_i(), "unit ids (from list_units)", minItems=1)

UNTIL = _obj(
    {
        "core_damaged": _b("a core lost health"),
        "building_destroyed": _b(),
        "building_damaged": {
            "description": "true (any hit) or hp fraction 0-1: a building was hit and is now below it",
            "oneOf": [_b(), _n()],
        },
        "unit_lost": _b(),
        "enemy_near": _obj(
            {"x": _n(), "y": _n(), "radius": _n()},
            ["x", "y", "radius"],
            "enemy unit within radius tiles of (x,y)",
        ),
        "wave_spawned": _b(),
        "wave_in": _n("seconds: the wave countdown crosses below this"),
        "build_queue_empty": _b("your builder finished its queue"),
        "item_at_least": _obj({"item": _s(), "amount": _i()}, ["item", "amount"]),
        "power_balance_below": _n("power/s: some graph's balance falls below this"),
        "objective_completed": _b(),
        "team_message": _b(),
    },
    desc="Stop early when any of these fires (never before the minimum advance). Game over and core destroyed always stop.",
)

PLAN = _obj(
    {
        "block": _s("block name, e.g. duo, mechanical-drill, conveyor"),
        "x": X,
        "y": Y,
        "rotation": ROT,
        "config": CONFIG,
    },
    ["block", "x", "y"],
)


@dataclass(frozen=True)
class ToolDef:
    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    group: str  # session | wait | status | observe | action | mlog | notes | reference
    mutating: bool = False  # queues actions (charges action_cost_ticks)
    free: bool = False  # does not count against max_calls_per_turn


def _out(props: dict[str, Any] | None = None, desc: str = "") -> dict[str, Any]:
    d: dict[str, Any] = {"type": "object", "properties": props or {}, "additionalProperties": True}
    if desc:
        d["description"] = desc
    return d


_ACTION_OUT = _out(
    {
        "queued": _i("actions accepted into the pending queue"),
        "ids": _s("pending action ids, e.g. p3-p9"),
        "rejected": _arr(
            _out({"i": _i("index in this call"), "code": _s(), "msg": _s()}),
            "actions refused now (with fix hints)",
        ),
        "warnings": _arr(_out({"i": _i(), "code": _s(), "msg": _s()})),
        "pending": _i("total pending actions"),
        "applies": _s("when the actions take effect"),
    }
)

_DIGEST_PROPS: dict[str, Any] = {
    "tick": _i(),
    "turn": _i(),
    "wave": _i(),
    "wave_in": _n("seconds to next wave"),
    "enemies": _i(),
    "core_hp": _n("lowest core hp fraction"),
    "items": _out(desc="core items"),
    "rate": _out(desc="net change per minute since the last turn"),
    "me": _out(desc="your builder unit and its build queue"),
    "pending": _out(desc="queued, not yet applied actions"),
    "left": _out(desc="remaining budgets"),
}

TOOLS: tuple[ToolDef, ...] = (
    # ---------------------------------------------------------------- session
    ToolDef(
        "server_info",
        "Engine version, commit, content hash, benchmark revision and API limits.",
        _obj(),
        _out({"engine": _s(), "benchmark_revision": _s(), "content_hash": _s()}),
        "session",
        free=True,
    ),
    ToolDef(
        "get_briefing",
        "Scenario briefing: objective, win/loss, rules, budgets, your team. Call this first; the game is paused until you do.",
        _obj(),
        _out({"scenario": _s(), "objective": _s(), "budgets": _out()}),
        "session",
        free=True,
    ),
    ToolDef(
        "episode_status",
        "Phase, tick, turn, remaining budgets and score so far.",
        _obj(),
        _out({"phase": _s(), "tick": _i(), "turn": _i(), "left": _out()}),
        "session",
        free=True,
    ),
    ToolDef(
        "resign",
        "End your participation. In a single-slot episode this ends the episode and scores it.",
        _obj(),
        _out({"finished": _b()}),
        "session",
        free=True,
    ),
    # ---------------------------------------------------------------- wait / status
    ToolDef(
        "wait",
        "Advance the game up to max_ticks (60 ticks = 1 s). Queued actions are applied first. Stops early when an `until` condition fires, "
        "but not before the minimum advance (30 ticks + 5 per action call this turn). Returns events, dropped actions and a status digest.",
        _obj(
            {
                "max_ticks": _i("default 300, at most 3600", minimum=1),
                "until": UNTIL,
            }
        ),
        _out(
            {
                "advanced": _i(),
                "reason": _s("max_ticks or the condition that fired"),
                "events": _arr(_out()),
                "dropped": _arr(_out()),
                **_DIGEST_PROPS,
            }
        ),
        "wait",
        free=True,
    ),
    ToolDef(
        "get_status",
        "Status digest now: tick, wave and countdown, enemies, core hp, items with net/min rates, your builder, pending actions, budgets. "
        "full=true adds next waves, power, units, cores, objectives.",
        _obj({"full": _b()}),
        _out(_DIGEST_PROPS),
        "status",
    ),
    # ---------------------------------------------------------------- observation
    ToolDef(
        "get_map_info",
        "Map size, name, spawn points, cores, playable area (building outside it fails as `darkness`).",
        _obj(),
        _out({"width": _i(), "height": _i(), "spawns": _arr(_out()), "cores": _arr(_out())}),
        "observe",
    ),
    ToolDef(
        "observe_region",
        "Tile grid, max 64x64. Rows run from the top (highest y) down; columns from x. Each layer has a legend; `.` is empty. "
        "Layers: block (buildings; # = rock wall), ore, floor, team.",
        _obj(
            {
                "x": _i("left tile"),
                "y": _i("bottom tile"),
                "w": _i("width", minimum=1, maximum=64),
                "h": _i("height", minimum=1, maximum=64),
                "layers": _arr(_s(enum=["block", "ore", "floor", "team"]), "default [block, ore]"),
            },
            ["x", "y", "w", "h"],
        ),
        _out(
            {
                "x": _i(),
                "y": _i(),
                "w": _i(),
                "h": _i(),
                "block": _out(desc="{legend, rows}"),
                "ore": _out(desc="{legend, rows}"),
            }
        ),
        "observe",
    ),
    ToolDef(
        "find_ores",
        "Ore clusters (8-connected), biggest or nearest first: item, size, a representative tile, bounding box, free tiles.",
        _obj(
            {
                "item": _s("copper, lead, sand, coal, titanium, scrap..."),
                "near": POINT,
                "radius": _n(),
                "limit": _i("default 12"),
            }
        ),
        _out({"clusters": _arr(_out())}),
        "observe",
    ),
    ToolDef(
        "list_buildings",
        "Your buildings (or team=enemy). Filter by block, rect, or near+radius. detail: brief (default), full, count (totals by block). Runs of identical adjacent tiles are merged. Paginate with cursor.",
        _obj(
            {
                "team": _s("default: your team; enemy = wave team"),
                "block": _s(),
                "rect": _obj({"x": _i(), "y": _i(), "w": _i(), "h": _i()}, ["x", "y", "w", "h"]),
                "near": POINT,
                "radius": _n("default 10 with near"),
                "status": _s("e.g. active, noInput, noOutput"),
                "detail": _s(enum=["brief", "full", "count"]),
                "limit": _i("default 50, max 500"),
                "cursor": _i("from `next` of the previous page"),
            }
        ),
        _out({"total": _i(), "buildings": _arr(_out()), "runs": _arr(_out()), "next": _i()}),
        "observe",
    ),
    ToolDef(
        "inspect",
        "One tile or building in full (floor, ore, block, items, power, config, sense values), or a unit by id.",
        _obj({"x": X, "y": Y, "unit": _i("unit id instead of x,y")}),
        _out(),
        "observe",
    ),
    ToolDef(
        "list_units",
        "Units (team default: yours; team=enemy or all). Filter by type, rect, near+radius, ids. detail: brief, full, count (totals by type).",
        _obj(
            {
                "team": _s(),
                "type": _s(),
                "rect": _obj({"x": _i(), "y": _i(), "w": _i(), "h": _i()}, ["x", "y", "w", "h"]),
                "near": POINT,
                "radius": _n(),
                "ids": _arr(_i()),
                "detail": _s(enum=["brief", "full", "count"]),
                "limit": _i(),
                "cursor": _i(),
            }
        ),
        _out({"total": _i(), "units": _arr(_out()), "next": _i()}),
        "observe",
    ),
    ToolDef(
        "power_graphs",
        "Power networks: producers, consumers, batteries, balance and satisfaction per second.",
        _obj({"detail": _s(enum=["brief", "full"])}),
        _out({"graphs": _arr(_out())}),
        "observe",
    ),
    ToolDef(
        "wave_info",
        "Upcoming waves: countdown, enemy groups per wave, ground or air, spawn points.",
        _obj({"n": _i("waves to show, default 3")}),
        _out({"current_wave": _i(), "waves": _arr(_out())}),
        "observe",
    ),
    ToolDef(
        "minimap",
        "PNG overview of the whole map (1 px per tile, north up, buildings in team colours, units on top).",
        _obj({"scale": _i("1-4, default 1", minimum=1, maximum=4)}),
        _out({"width": _i(), "height": _i()}),
        "observe",
    ),
    # ---------------------------------------------------------------- actions
    ToolDef(
        "move_unit",
        "Move your builder toward (x, y) tiles. Building and item transfer need you within about 27 tiles of the target. Queued; applied at the next wait.",
        _obj({"x": _n(), "y": _n()}, ["x", "y"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "build",
        "Queue blocks to build: plans [{block,x,y,rotation?,config?}] (or a single block,x,y). Multi-tile blocks are addressed by origin tile "
        "(2x2: x,y is the bottom-left). Validated now, applied at the next wait; the builder then constructs them over game time.",
        _obj(
            {
                "plans": _arr(PLAN, "up to 64"),
                "block": _s("single-plan shorthand"),
                "x": X,
                "y": Y,
                "rotation": ROT,
                "config": CONFIG,
            }
        ),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "build_line",
        "Queue a straight line of one block (conveyors, walls...). Rotation defaults to the line direction. Conveyors auto-bridge short obstacles.",
        _obj(
            {
                "block": _s(),
                "from": POINT,
                "to": POINT,
                "rotation": ROT,
                "config": CONFIG,
                "auto_bridge": _b("default true"),
            },
            ["block", "from", "to"],
        ),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "build_schematic",
        "Queue a base64 schematic centred on (x, y). Fails if the scenario disallows schematics.",
        _obj({"data": _s("base64 schematic"), "x": X, "y": Y, "rotation": ROT}, ["data", "x", "y"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "deconstruct",
        "Queue removal of buildings at (x,y) or the rectangle (x,y)-(x2,y2). Refunds part of the cost.",
        _obj({"x": X, "y": Y, "x2": _i(), "y2": _i()}, ["x", "y"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "cancel_plans",
        "Cancel build plans in the rectangle (x,y)-(x2,y2), or all of them: pending ones are dropped now, plans already in the builder's queue at the next wait.",
        _obj({"x": X, "y": Y, "x2": _i(), "y2": _i()}),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "rotate",
        "Rotate the building at (x,y) to rotation 0-3, or direction cw/ccw.",
        _obj({"x": X, "y": Y, "rotation": ROT, "direction": _s(enum=["cw", "ccw"])}, ["x", "y"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "configure",
        "Set a building's config: sorter/unloader item, power node links (list of {x,y} replaces all), bridge target {x,y} or null, unit factory plan, switch bool, message text. Processors: use write_processor.",
        _obj({"x": X, "y": Y, "value": CONFIG}, ["x", "y", "value"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "command_units",
        "Order your commandable units (ids from list_units). command: move, repair, rebuild, assist, mine...; target {x,y}, {unit:id} or {build:{x,y}}.",
        _obj(
            {
                "units": UNITS,
                "command": _s(),
                "target": {"description": "{x,y} | {unit:id} | {build:{x,y}}"},
                "queue": _b(),
            },
            ["units"],
        ),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "set_stance",
        "Set a stance on units: stop, holdfire, pursuetarget, patrol, ram, boost, holdposition, mineauto, or an item name (mine that item).",
        _obj({"units": UNITS, "stance": _s(), "enable": _b("default true")}, ["units", "stance"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "transfer_items",
        "Move items between your builder and a building within range: mode take (building -> unit; needs item, amount) or give (unit -> building, deposits what you carry).",
        _obj({"x": X, "y": Y, "mode": _s(enum=["take", "give"]), "item": _s(), "amount": _i()}, ["x", "y"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "team_chat",
        "Post a team chat message (max 150 chars). Shows up in team messages.",
        _obj({"text": _s()}, ["text"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "ping",
        "Ping a map location for your team (optional text, max 150 chars).",
        _obj({"x": X, "y": Y, "text": _s()}, ["x", "y"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    # ---------------------------------------------------------------- mlog
    ToolDef(
        "write_processor",
        "Install mlog code into your processor at (x,y) (validated first; line-numbered errors). links: optional [{x,y}] replaces its links. Applied at the next wait; resets its variables.",
        _obj(
            {"x": X, "y": Y, "code": _s("mlog source, one instruction per line"), "links": _arr(POINT)},
            ["x", "y", "code"],
        ),
        _ACTION_OUT,
        "mlog",
        mutating=True,
    ),
    ToolDef(
        "link_processor",
        "Add or remove processor links to buildings (same team, in range). add/remove: lists of {x,y}.",
        _obj({"x": X, "y": Y, "add": _arr(POINT), "remove": _arr(POINT)}, ["x", "y"]),
        _ACTION_OUT,
        "mlog",
        mutating=True,
    ),
    ToolDef(
        "read_processor",
        "Processor state now: counter, bound unit, non-constant variables, text buffer, code.",
        _obj({"x": X, "y": Y}, ["x", "y"]),
        _out(),
        "mlog",
    ),
    ToolDef(
        "validate_mlog",
        "Parse and lint mlog code with line numbers; no game effect, no tick cost.",
        _obj({"code": _s()}, ["code"]),
        _out(
            {"ok": _b(), "errors": _arr(_out()), "warnings": _arr(_out()), "statements": _i(), "bytes": _i()}
        ),
        "mlog",
        free=True,
    ),
    ToolDef(
        "mlog_reference",
        "Syntax of one mlog instruction, or the list of all 28 available to normal processors.",
        _obj({"instruction": _s()}),
        _out({"instructions": _arr(_out())}),
        "mlog",
        free=True,
    ),
    # ---------------------------------------------------------------- notes / manual
    ToolDef(
        "notes_read",
        "Read your 8 KB scratchpad (also shown in status digests).",
        _obj(),
        _out({"notes": _s(), "bytes": _i()}),
        "notes",
        free=True,
    ),
    ToolDef(
        "notes_write",
        "Replace (or append to) your 8 KB scratchpad. Survives context loss; keep plans and coordinates here.",
        _obj({"text": _s(), "append": _b()}, ["text"]),
        _out({"bytes": _i()}),
        "notes",
        free=True,
    ),
    ToolDef(
        "api_manual",
        "How this API works. topic: overview, timing, observation, actions, mlog, errors, scoring. No topic lists them.",
        _obj({"topic": _s()}),
        _out({"topic": _s(), "text": _s()}),
        "reference",
        free=True,
    ),
    ToolDef(
        "lookup",
        "Basic stats of a block, item or unit by name (cost, size, health, range).",
        _obj({"name": _s()}, ["name"]),
        _out(),
        "reference",
        free=True,
    ),
)

TOOL_BY_NAME = {t.name: t for t in TOOLS}

# Tools usable before get_briefing (everything else answers `briefing_required`).
PRE_JOIN_OK = frozenset(
    {
        "server_info",
        "get_briefing",
        "episode_status",
        "api_manual",
        "mlog_reference",
        "validate_mlog",
        "lookup",
        "notes_read",
        "notes_write",
    }
)
# Tools that still answer after the episode finished.
POST_FINISH_OK = frozenset(
    {
        "server_info",
        "get_briefing",
        "episode_status",
        "api_manual",
        "mlog_reference",
        "validate_mlog",
        "lookup",
        "notes_read",
    }
)
