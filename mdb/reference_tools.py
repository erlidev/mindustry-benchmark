"""Tool definitions for the game-reference tools (implemented in ``reference.py``). Kept apart from ``tools.py`` so the
adapter's tool registry only needs one import. Descriptions are deliberately short (tool-list size is a fixed context cost).
"""

from __future__ import annotations

from .reference import TOOL_NAMES
from .tools import ToolDef, _arr, _i, _obj, _out, _s

REFERENCE_TOOLS: tuple[ToolDef, ...] = (
    ToolDef(
        "reference_index",
        "Manual sections, content counts and reference version.",
        _obj(),
        _out(),
        "reference",
    ),
    ToolDef(
        "read_manual",
        "Read a manual section or chapter (e.g. power.graphs). cursor pages long text.",
        _obj({"section": _s(), "cursor": _s()}, ["section"]),
        _out(),
        "reference",
    ),
    ToolDef(
        "lookup",
        "Full record by name: stats, derived rates (items/s, dps), research.",
        _obj({"name": _s()}, ["name"]),
        _out(),
        "reference",
    ),
    ToolDef(
        "list_content",
        "List a content type (block, unit, item, liquid, status, sector...). filter: category, buildable_now or name part.",
        _obj({"type": _s(), "filter": _s(), "cursor": _s()}, ["type"]),
        _out(),
        "reference",
    ),
    ToolDef(
        "search_reference",
        "Search manual and content; returns ids for read_manual/lookup.",
        _obj({"query": _s(), "limit": _i()}, ["query"]),
        _out(),
        "reference",
    ),
    ToolDef(
        "recipe_graph",
        "Makers and users of an item or liquid, rates per minute; depth 2-3 follows inputs.",
        _obj({"name": _s(), "depth": _i()}, ["name"]),
        _out(),
        "reference",
    ),
    ToolDef(
        "compare",
        "Compare 2-6 entries of one type.",
        _obj({"names": _arr(_s())}, ["names"]),
        _out(),
        "reference",
    ),
    ToolDef(
        "rules_summary",
        "This episode's rules, one line each.",
        _obj(),
        _out(),
        "reference",
    ),
    ToolDef(
        "mlog_reference",
        "Syntax of one mlog instruction, or the list of all 28 available to normal processors.",
        _obj({"instruction": _s()}),
        _out(),
        "mlog",
    ),
)

# `tech_tree` is implemented (reference.tech_tree) but not listed until the campaign milestone, to keep the tool list short.
REFERENCE_TOOL_NAMES = frozenset(t.name for t in REFERENCE_TOOLS)
assert REFERENCE_TOOL_NAMES <= set(TOOL_NAMES)
