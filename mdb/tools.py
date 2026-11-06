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
POINT = {"description": "{x,y} or [x,y]"}
ROT = _i("0=+x 1=+y 2=-x 3=-y", minimum=0, maximum=3)
X = _i()
Y = _i()
CONFIG = {"description": "item/liquid/unit name, bool, {x,y}, [{x,y}] or null (clear)"}
UNITS = _arr(_i(), "unit ids", minItems=1)

UNTIL = _obj(
    {
        "core_damaged": _b(),
        "building_destroyed": _b(),
        "building_damaged": {
            "description": "true, or hp fraction 0-1",
            "oneOf": [_b(), _n()],
        },
        "unit_lost": _b(),
        "enemy_near": _obj(
            {"x": _n(), "y": _n(), "radius": _n()},
            ["x", "y", "radius"],
        ),
        "wave_spawned": _b(),
        "wave_in": _n("seconds"),
        "build_queue_empty": _b(),
        "item_at_least": _obj({"item": _s(), "amount": _i()}, ["item", "amount"]),
        "power_balance_below": _n("power/s"),
        "objective_completed": _b(),
        "team_message": _b(),
        "research_affordable": {
            "description": "campaign: true = any research node becomes affordable, or a node name",
            "oneOf": [_b(), _s()],
        },
    },
    desc="stop early when one fires",
)

PLAN = _obj(
    {
        "block": _s("e.g. duo"),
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
        "queued": _i("actions accepted this call"),
        "ids": _s("pending action ids, e.g. p3-p9; they run at the next wait"),
    },
)

_DIGEST_PROPS: dict[str, Any] = {
    "tick": _i(),
    "turn": _i(),
    "wave": _i(),
    "wave_in_s": _n(),
    "enemies": _i(),
    "core_pct": _i(),
    "items": _out(),
    "rate": _out(),
    "me": _out(),
    "pending": _out(),
    "left": _out(),
}

TOOLS: tuple[ToolDef, ...] = (
    # ---------------------------------------------------------------- session
    ToolDef(
        "server_info",
        "Engine version, commit, content hash, benchmark revision, reference hash, MCP protocol and API limits (free).",
        _obj(),
        _out(),
        "session",
        free=True,
    ),
    ToolDef(
        "get_briefing",
        "Scenario, objective, win/loss, rules, budgets, your team. Call first; the game stays paused until you do.",
        _obj(),
        _out(),
        "session",
        free=True,
    ),
    ToolDef(
        "episode_status",
        "Episode phase, current tick and turn, remaining budgets (turns, ticks, tool calls) and the score so far (free, no game time).",
        _obj(),
        _out({"phase": _s(), "tick": _i(), "turn": _i()}),
        "session",
        free=True,
    ),
    ToolDef(
        "resign",
        "Give up: ends your participation and, in a single-agent episode, the episode itself, which is scored as it stands. Cannot be undone.",
        _obj(),
        _out(),
        "session",
        free=True,
    ),
    # ---------------------------------------------------------------- wait / status
    ToolDef(
        "wait",
        "Apply the queued actions (build, move, transfer...), then let the game run up to max_ticks (60 ticks = 1 game second; default 300, max 3600). Stops early when an `until` condition fires, but never before the minimum advance (30 ticks + 5 per action call this turn). Returns what happened (events), actions that were dropped, and the new status digest. Nothing in the game moves until you call wait.",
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
            }
        ),
        "wait",
        free=True,
    ),
    ToolDef(
        "get_status",
        "Status digest now (free, no game time): tick, wave and countdown, enemy count, core hp %, core items with net change per minute and delivered income, issues (drills with nowhere to deliver, turrets without ammo, unpowered blocks, stalled build plans), map objectives, your builder (position, carried items, build queue), pending actions, remaining budgets. full=true adds wave list, power, units, cores.",
        _obj({"full": _b()}),
        _out(_DIGEST_PROPS),
        "status",
    ),
    # ---------------------------------------------------------------- observation
    ToolDef(
        "get_map_info",
        "Map size in tiles, enemy spawns (ground and air), the ground route to your core with walking times per unit type, drop-zone radius (no building near spawns), cores, playable area (building outside it fails as `darkness`) and an ASCII overview (cols = width in characters).",
        _obj({"cols": _i("overview width in characters, 8-128, default 40"), "overview": _b("default true")}),
        _out(),
        "observe",
    ),
    ToolDef(
        "observe_region",
        "Tile grid, max 64x64, top row = highest y. Layers: block (# = rock), ore, floor, team; each has a legend, `.` = empty.",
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
        _out(),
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
        _out(),
        "observe",
    ),
    ToolDef(
        "list_buildings",
        "Your buildings (team=enemy for the wave team). Filter by block, rect, near+radius, status. detail: brief (default), full, count (totals by block), ghosts (rebuild plans of destroyed blocks; clear with cancel_plans ghosts=true). hp is a 0-1 fraction; identical adjacent tiles are merged into runs. Page with cursor.",
        _obj(
            {
                "team": _s("default: your team; enemy = wave team"),
                "block": _s(),
                "rect": _obj({"x": _i(), "y": _i(), "w": _i(), "h": _i()}, ["x", "y", "w", "h"]),
                "near": POINT,
                "radius": _n("default 10 with near"),
                "status": _s("e.g. active, noInput, noOutput"),
                "detail": _s(enum=["brief", "full", "count", "ghosts"]),
                "limit": _i("default 50, max 500"),
                "cursor": _i("from `next` of the previous page"),
            }
        ),
        _out({"total": _i(), "next": _i()}),
        "observe",
    ),
    ToolDef(
        "inspect",
        "One tile (x,y in tiles) or building in full: floor, ore, block, items, power, config, status; or a unit by id.",
        _obj({"x": X, "y": Y, "unit": _i("unit id instead of x,y")}),
        _out(),
        "observe",
    ),
    ToolDef(
        "list_units",
        "Units (team default yours; enemy or all). Filter by type, rect, near+radius, ids. detail: brief, full, count. hp is a 0-1 fraction.",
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
        _out({"total": _i(), "next": _i()}),
        "observe",
    ),
    ToolDef(
        "power_graphs",
        "Power networks: producers, consumers, batteries, balance and satisfaction. Rates are power units per second (the in-game UI shows per second).",
        _obj({"detail": _s(enum=["brief", "full"])}),
        _out(),
        "observe",
    ),
    ToolDef(
        "wave_info",
        "Upcoming waves: countdown in seconds, enemy groups by unit type and count, ground or air, spawn points.",
        _obj({"n": _i("waves to show, default 3")}),
        _out(),
        "observe",
    ),
    ToolDef(
        "minimap",
        "PNG overview of the whole map (1 px per tile, +y up so north is the top, colours per terrain/team). Use screenshot for detail.",
        _obj({"scale": _i("1-4, default 1", minimum=1, maximum=4)}),
        _out(),
        "observe",
    ),
    ToolDef(
        "screenshot",
        "Picture of the real game for a tile rectangle (+y up, rulers). highlight: block/unit/item names, enemies, units, cores, damaged, "
        'spawns, path, plans, "x,y". ~400-1500 image tokens.',
        _obj(
            {
                "x": _i("left tile; default: around your builder"),
                "y": _i("bottom tile"),
                "w": _i("default 32", minimum=1, maximum=64),
                "h": _i("default 32", minimum=1, maximum=64),
                "scale": _i("px per tile, default 16; 32 allows 40 tiles/side", enum=[8, 16, 32]),
                "highlight": _arr(_s(), 'up to 8, e.g. ["conveyor", "enemies"]'),
                "grid": _i("grid line every N tiles", minimum=0, maximum=64),
            },
        ),
        _out(),
        "observe",
    ),
    # ---------------------------------------------------------------- actions
    ToolDef(
        "move_unit",
        "Move your builder toward (x, y). Building and item transfer need you within ~27 tiles. Applied at the next wait.",
        _obj({"x": _n(), "y": _n()}, ["x", "y"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "build",
        "Queue blocks: plans [{block,x,y,rotation?,config?}] or one block,x,y. Multi-tile blocks use their origin tile (2x2: bottom-left). Validated now, applied at the next wait; the builder then constructs over game time.",
        _obj(
            {
                "plans": _arr(PLAN, "max 64"),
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
        "Queue a straight line of one block (conveyors, walls...). Rotation defaults to the line direction; conveyors auto-bridge short obstacles.",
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
        "Queue removal of the building at (x,y) or in the rectangle (x,y)-(x2,y2); refunds part of the cost.",
        _obj({"x": X, "y": Y, "x2": _i(), "y2": _i()}, ["x", "y"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "cancel_plans",
        "Cancel build plans in the rectangle (x,y)-(x2,y2), or all: pending ones now, the builder's queue at the next wait. ghosts=true also clears the team's rebuild plans of destroyed blocks.",
        _obj({"x": X, "y": Y, "x2": _i(), "y2": _i(), "ghosts": _b()}),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "rotate",
        "Rotate the building at tile (x,y) to rotation 0-3 (0=+x 1=+y 2=-x 3=-y) or by direction cw/ccw. Applied at the next wait.",
        _obj({"x": X, "y": Y, "rotation": ROT, "direction": _s(enum=["cw", "ccw"])}, ["x", "y"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "configure",
        "Set a building's config: sorter/unloader item, power node links (list replaces all), bridge target or null, unit factory plan, switch bool, message text. Processors: write_processor.",
        _obj({"x": X, "y": Y, "value": CONFIG}, ["x", "y", "value"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "command_units",
        "Order commandable units (ids from list_units). command: move, repair, rebuild, assist, mine...; target {x,y}, {unit:id} or {build:{x,y}}.",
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
        "Set a unit stance: stop, holdfire, pursuetarget, patrol, ram, boost, holdposition, mineauto, or an item name (mine it).",
        _obj({"units": UNITS, "stance": _s(), "enable": _b("default true")}, ["units", "stance"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "transfer_items",
        "Hand-carry items like a player. mode take (item, amount) moves items from a building (core, drill...) into your builder, which carries one item type, up to 30 (alpha). mode give deposits the whole stack into a building (turret, crafter, core). The building must be within 27 tiles of the builder; take and give are separate actions (queue take then give in one turn). Deposits run 0.5-2 s of game time apart during the wait; the result says how many ticks.",
        _obj({"x": X, "y": Y, "mode": _s(enum=["take", "give"]), "item": _s(), "amount": _i()}, ["x", "y"]),
        _ACTION_OUT,
        "action",
        mutating=True,
    ),
    ToolDef(
        "team_chat",
        "Post a team chat message (max 150 chars).",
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
        "Install mlog code into the processor at (x,y): validated first (line-numbered errors), applied at the next wait, resets its variables. links replaces its links.",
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
        "Add or remove processor links to same-team buildings in range.",
        _obj({"x": X, "y": Y, "add": _arr(POINT), "remove": _arr(POINT)}, ["x", "y"]),
        _ACTION_OUT,
        "mlog",
        mutating=True,
    ),
    ToolDef(
        "read_processor",
        "Processor state now: counter, bound unit, variables, text buffer, code.",
        _obj({"x": X, "y": Y}, ["x", "y"]),
        _out(),
        "mlog",
    ),
    ToolDef(
        "validate_mlog",
        "Lint mlog code with line numbers; no game effect, no tick cost.",
        _obj({"code": _s()}, ["code"]),
        _out({"ok": _b(), "errors": _arr(_out())}),
        "mlog",
        free=True,
    ),
    # ---------------------------------------------------------------- notes / manual
    ToolDef(
        "notes_read",
        "Read your notes (8 KB scratchpad that survives across turns; also shown in digests).",
        _obj(),
        _out(),
        "notes",
        free=True,
    ),
    ToolDef(
        "notes_write",
        "Replace (or append to) your 8 KB scratchpad. Survives context loss; keep plans and coordinates here.",
        _obj({"text": _s(), "append": _b()}, ["text"]),
        _out(),
        "notes",
        free=True,
    ),
    ToolDef(
        "api_manual",
        "How this API works. topic: overview, timing, observation, actions, mlog, errors, scoring; none lists them.",
        _obj({"topic": _s()}),
        _out(),
        "reference",
        free=True,
    ),
)

# Reference tools (mdb/reference_tools.py) replace the old lookup / mlog_reference; imported here, after ToolDef and the schema helpers exist.
from .reference_tools import REFERENCE_TOOL_NAMES, REFERENCE_TOOLS  # noqa: E402

TOOLS = TOOLS + REFERENCE_TOOLS

# Campaign tools (mdb/campaign_tools.py) are known to the service (validation, annotations) but listed to agents only in campaign episodes.
from .campaign_tools import CAMPAIGN_TOOL_NAMES, CAMPAIGN_TOOLS  # noqa: E402, F401  (re-exported)

TOOL_BY_NAME = {t.name: t for t in TOOLS + CAMPAIGN_TOOLS}


# ---------------------------------------------------------------- wire form (what tools/list sends)
# The full schemas above are what the service validates arguments against (strict, additionalProperties false). The
# copies listed to agents are stripped of everything that costs context without helping a model: closed-object markers,
# empty property lists and, for output schemas, descriptions (the text rendering already explains the result).


def _strip(node: Any, descriptions: bool) -> Any:
    if isinstance(node, list):
        return [_strip(x, descriptions) for x in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for k, v in node.items():
        if k == "additionalProperties" and v in (False, True):
            continue
        if k == "properties" and not v:
            continue
        if k in ("minimum", "maximum", "minItems"):
            continue  # still enforced by the service's validator
        if k == "description" and not descriptions and isinstance(v, str):
            continue
        if k == "items" and not descriptions and v == {"type": "object"}:
            continue  # output arrays of loose objects: {"type": "array"} says enough
        # property names are not keywords: recurse into their values only
        out[k] = (
            {n: _strip(sub, descriptions) for n, sub in v.items()}
            if k == "properties"
            else _strip(v, descriptions)
        )
    return out


def wire_input_schema(schema: dict[str, Any]) -> dict[str, Any]:
    return _strip(schema, True)


def wire_output_schema(schema: dict[str, Any]) -> dict[str, Any]:
    return _strip(schema, False)


# MCP tool annotations (spec 2025-06-18+). Defaults are readOnly=false, destructive=true, idempotent=false, openWorld=true,
# so only deviations are listed (openWorldHint=false is omitted too: it costs ~190 tokens over 37 tools and no client acts on it).
_READ_ONLY = frozenset(
    {
        "server_info", "episode_status", "get_status", "get_map_info", "observe_region", "find_ores", "list_buildings",
        "inspect", "list_units", "power_graphs", "wave_info", "minimap", "screenshot", "read_processor", "validate_mlog",
        "mlog_reference", "notes_read", "api_manual", "lookup", "reference_index", "read_manual", "list_content",
        "search_reference", "recipe_graph", "compare", "rules_summary",
        "campaign_overview", "sector_info", "tech_tree",
    }
)  # fmt: skip
_DESTRUCTIVE = frozenset({"resign", "deconstruct", "notes_write", "launch"})
_IDEMPOTENT = frozenset(
    {
        "get_briefing",
        "move_unit",
        "configure",
        "set_stance",
        "write_processor",
        "link_processor",
        "cancel_plans",
    }
)


def annotations_for(name: str) -> dict[str, bool]:
    a: dict[str, bool] = {}
    if name in _READ_ONLY:
        a["readOnlyHint"] = True
    else:
        if name not in _DESTRUCTIVE:
            a["destructiveHint"] = False
        if name in _IDEMPOTENT:
            a["idempotentHint"] = True
    return a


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

# The knowledge tools are read-only and need no game state, so they work before get_briefing and after the episode ends.
PRE_JOIN_OK = PRE_JOIN_OK | REFERENCE_TOOL_NAMES
POST_FINISH_OK = POST_FINISH_OK | REFERENCE_TOOL_NAMES
