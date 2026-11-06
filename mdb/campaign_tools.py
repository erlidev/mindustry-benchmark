"""Tool definitions and text renderings of the campaign tools (spec "Campaign mode"). Kept apart from ``tools.py`` like the
reference tools; the game rules live in the worker (``mdb.worker.campaign``) and the episode (``mdb/campaign.py``).
Listed to agents only in campaign episodes (``mdb/server.py``); in other episodes they answer ``not_available``.
"""

from __future__ import annotations

from typing import Any

from . import render
from .tools import ToolDef, _i, _obj, _out, _s

CAMPAIGN_TOOLS: tuple[ToolDef, ...] = (
    ToolDef(
        "campaign_overview",
        "Campaign state: current sector, your bases (items, production/min), sectors captured / in progress / available to launch, research progress, campaign minutes.",
        _obj(),
        _out(),
        "campaign",
    ),
    ToolDef(
        "sector_info",
        "One sector: capture condition, difficulty, resources, neighbours, and whether/how you can launch there (from which base, core types, launch capacity). id: preset name (frozenForest) or number.",
        _obj({"sector": _s("preset name or sector number")}, ["sector"]),
        _out(),
        "campaign",
    ),
    ToolDef(
        "tech_tree",
        "Research tree. filter: researchable (default), unlocked, locked, all. node=<name> shows one node (cost, paid so far, what it needs). Costs are paid from the items of all your bases pooled together.",
        _obj(
            {
                "filter": _s(enum=["researchable", "unlocked", "locked", "all"]),
                "node": _s(),
                "limit": _i("default 40"),
            }
        ),
        _out(),
        "campaign",
    ),
    ToolDef(
        "research",
        "Spend pooled base items on a researchable node (parent researched, objectives done). Pays what is available; partial progress is kept, so call again later. Unlocks blocks/units for building.",
        _obj({"node": _s("e.g. junction")}, ["node"]),
        _out(),
        "campaign",
    ),
    ToolDef(
        "launch",
        "Go to a sector. Your own base: free switch. A new sector: launch from a base (the current one by default) paying the core cost plus a loadout (items=all by default, up to the launch capacity). Clears queued plans.",
        _obj(
            {
                "sector": _s("preset name or number"),
                "from": _s("launching base; default the current sector"),
                "core": _s(
                    "core-shard (default), core-foundation, core-nucleus (what the base's core allows)"
                ),
                "items": {
                    "type": "object",
                    "description": "loadout {item: amount}; default: as much as fits",
                    "additionalProperties": {"type": "integer"},
                },
            },
            ["sector"],
        ),
        _out(),
        "campaign",
    ),
    ToolDef(
        "mine",
        "Mine an ore tile by hand with your builder (the way to get the first copper): it must be within ~8 tiles (move_unit first); mined items go straight to the core while the core is within ~27 tiles. Keeps mining during waits until you move away. No x,y stops.",
        _obj({"x": _i(), "y": _i()}),
        _out(),
        "campaign",
    ),
    ToolDef(
        "travel_to_planet",
        "Reserved for the Erekir campaign; always answers not_permitted in this version.",
        _obj({"planet": _s()}, ["planet"]),
        _out(),
        "campaign",
    ),
)

CAMPAIGN_TOOL_NAMES = frozenset(t.name for t in CAMPAIGN_TOOLS)


# ---------------------------------------------------------------- renderings


def _items(d: dict[str, Any] | None) -> str:
    return ", ".join(f"{k} {v}" for k, v in (d or {}).items()) or "none"


def r_overview(d: dict[str, Any]) -> str:
    here = d.get("here") or {}
    out = [
        f"campaign {d.get('planet')} | {d.get('minutes')} min | turn {d.get('turn')}"
        + (
            f" | in {here.get('sector')}"
            + (f" wave {here.get('wave')}/{here['win_wave']}" if here.get("win_wave") else "")
            + (" CAPTURED" if here.get("captured") else "")
            + (" LOST (core destroyed)" if here.get("lost") else "")
            if here
            else ""
        )
    ]
    for b in d.get("bases", []):
        flags = "".join(f" [{k}]" for k in ("playing", "captured", "waves") if b.get(k))
        rate = f" | /min {_items(b['per_min'])}" if b.get("per_min") else ""
        out.append(f"base {b['sector']} {b.get('core', '')}{flags}: {_items(b.get('items'))}{rate}")
    p = d.get("presets") or {}
    out.append(
        f"captured: {', '.join(p.get('captured', [])) or '-'} | in progress: {', '.join(p.get('in_progress', [])) or '-'}"
        f" | can launch now: {', '.join(p.get('available', [])) or '-'} | locked: {p.get('locked', 0)}"
    )
    if d.get("lost"):
        out.append("lost: " + ", ".join(d["lost"]))
    r = d.get("research") or {}
    out.append(f"research {r.get('done')}/{r.get('total')} | pool (all bases): {_items(d.get('pool'))}")
    return "\n".join(out)


def r_sector_info(d: dict[str, Any]) -> str:
    head = (
        f"{d.get('sector')}"
        + (f" ({d['name']})" if d.get("name") else "")
        + f" #{d.get('id')} | {d.get('state')}"
    )
    if d.get("difficulty") is not None:
        head += f" | difficulty {d['difficulty']}"
    if d.get("capture"):
        head += f" | capture: {d['capture']}"
    if d.get("threat") is not None:
        head += f" | threat {d['threat']}" + (" enemy base" if d.get("enemy_base") else "")
    out = [head]
    if d.get("unlocked_by"):
        out.append(f"unlocked after {d['unlocked_by']}")
    if d.get("items"):
        out.append(f"items: {_items(d['items'])} | core {d.get('core')}")
    if d.get("resources"):
        out.append("resources: " + ", ".join(d["resources"]))
    out.append(
        "neighbours: "
        + ", ".join(f"{n['sector']}{'*' if n.get('base') else ''}" for n in d.get("neighbors", []))
        + " (* = your base)"
    )
    ln = d.get("launch") or {}
    if ln.get("here"):
        out.append("you are here")
    elif ln.get("possible"):
        s = "launch possible" + (f" from {ln['from']}" if ln.get("from") else "")
        for c in ln.get("cores", []):
            s += f"\n  {c['core']}: cost {_items(c['cost'])}, up to {c['capacity_per_item']} of each item"
        if ln.get("note"):
            s += f"\n  {ln['note']}"
        out.append(s)
    else:
        out.append("cannot launch: " + str(ln.get("why")))
    return "\n".join(out)


def _node_line(n: dict[str, Any]) -> str:
    s = f"{n['name']} [{n.get('type')}]"
    if n.get("state") != "researchable" and n.get("state"):
        s += f" {n['state']}"
    if n.get("cost"):
        s += f" cost {_items(n['cost'])}"
    if n.get("paid"):
        s += f" (paid {_items(n['paid'])})"
    if n.get("needs"):
        s += " needs: " + "; ".join(n["needs"])
    if n.get("parent") and n.get("state") == "locked":
        s += f" (after {n['parent']})"
    return s


def r_tech_tree(d: dict[str, Any]) -> str:
    if "nodes" not in d:
        s = _node_line(d)
        if d.get("children"):
            s += "\nunlocks next: " + ", ".join(d["children"])
        return s
    out = [
        f"tech {d['done']}/{d['total']} researched | pool: {_items(d.get('pool'))} | {d['filter']}: {d['matching']}"
        + (f" (showing {len(d['nodes'])})" if d.get("more") else "")
    ]
    out += [_node_line(n) for n in d["nodes"]]
    return "\n".join(out)


def r_research(d: dict[str, Any]) -> str:
    s = f"{d['node']}: spent {_items(d.get('spent'))}"
    if d.get("unlocked"):
        s += " -> RESEARCHED"
        if d.get("now_researchable"):
            s += "; now researchable: " + ", ".join(d["now_researchable"])
    else:
        s += (
            f" | still needs {_items(d.get('remaining'))} (more resources in your bases, then research again)"
        )
    return s


def r_launch(d: dict[str, Any]) -> str:
    s = f"now in {d['sector']} ({'continued save' if d.get('from_save') else 'new sector'}) {d.get('width')}x{d.get('height')}"
    if d.get("win_wave"):
        s += f" | survive to wave {d['win_wave']}"
    elif d.get("attack"):
        s += " | destroy the enemy cores"
    if d.get("from"):
        s += f" | launched from {d['from']} with {d.get('core')} + {_items(d.get('loadout'))}"
    if d.get("cleared_plans"):
        s += f" | {d['cleared_plans']} queued plans cleared"
    if d.get("core"):
        pass
    return s + (f"\n{d['next']}" if d.get("next") else "")


def r_mine(d: dict[str, Any]) -> str:
    if not d.get("mining"):
        return "stopped mining"
    return f"mining {d.get('item')} at about {d.get('per_min')}/min until you move away or the ore is out of reach (keep the core within ~27 tiles)"


def r_travel(d: dict[str, Any]) -> str:
    return str(d.get("text", ""))


render._RENDERERS.update(
    {
        "campaign_overview": r_overview,
        "sector_info": r_sector_info,
        "tech_tree": r_tech_tree,
        "research": r_research,
        "launch": r_launch,
        "mine": r_mine,
        "travel_to_planet": r_travel,
    }
)
