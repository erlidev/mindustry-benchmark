"""Context-size check: typical tool results must stay compact (AGENTS.md "agent-friendly MCP"; tokens ~ chars / 4)."""

from __future__ import annotations

import json
from pathlib import Path

from mcp_helpers import needs_worker, service, with_client  # noqa: F401

from mdb import baselines
from mdb.baselines import McpIO
from mdb.tools import TOOLS

pytestmark = needs_worker


def tokens(s: str) -> int:
    return (len(s) + 3) // 4


def j(o) -> str:
    return json.dumps(o, separators=(",", ":"))


# (name, args, text-token budget). Budgets are ceilings with headroom over the measured values in docs/STATUS.md.
CASES = [
    ("get_briefing", {}, 700),
    ("get_status", {}, 450),
    ("get_status", {"full": True}, 650),
    ("observe_region", {"x": 118, "y": 40, "w": 32, "h": 32}, 1300),
    (
        "observe_region",
        {"x": 118, "y": 40, "w": 32, "h": 32, "layers": ["block", "ore", "floor", "team"]},
        2400,
    ),
    ("list_buildings", {}, 1500),
    ("list_buildings", {"detail": "count"}, 150),
    ("find_ores", {}, 450),
    ("wave_info", {"n": 3}, 250),
    ("list_units", {}, 200),
    ("get_map_info", {}, 800),  # includes the ~40-column ASCII overview and the enemy route
    ("get_map_info", {"overview": False}, 330),
    ("api_manual", {"topic": "timing"}, 900),
    ("mlog_reference", {}, 700),
]


def test_typical_results_are_compact(service):  # noqa: F811
    ep = service.manager.create("survival/ground-zero-15", 3)
    try:
        sizes: dict[str, dict] = {}

        async def go(c):
            io = McpIO(c)
            # play ~40 turns of the reference bot so the world has buildings, items and rates
            await io.call("get_briefing")
            layout = baselines.ground_zero_layout()
            plans = [
                {"block": b, "x": x, "y": y, "rotation": r} for _g, b, x, y, r in layout if b != "copper-wall"
            ][:60]
            await io.call("build", plans=plans)
            for _ in range(12):
                w = await io.call("wait", max_ticks=300)
            sizes["wait"] = {"text": tokens(w.text), "json": tokens(j(w.data))}
            w2 = await io.call("wait", max_ticks=300, until={"wave_spawned": True})
            sizes["wait (no events)"] = {"text": tokens(w2.text), "json": tokens(j(w2.data))}
            for name, args, budget in CASES:
                r = await c.call_tool(name, args)
                assert not r.is_error, (name, r.content)
                text = "\n".join(x.text for x in r.content if getattr(x, "type", "") == "text")
                key = name + (" " + j(args) if args else "")
                sizes[key] = {"text": tokens(text), "json": tokens(j(r.structured_content)), "budget": budget}
            return await c.list_tools()

        listed = with_client(service, ep.slots[0].token, go)
        sizes["tools/list (all)"] = {
            "text": tokens(
                j(
                    [
                        {"n": t.name, "d": t.description, "i": t.input_schema, "o": t.output_schema}
                        for t in listed.tools
                    ]
                )
            ),
            "json": len(TOOLS),
        }
        sizes["tools/list (input schemas+descriptions only)"] = {
            "text": tokens(j([{"n": t.name, "d": t.description, "i": t.input_schema} for t in listed.tools])),
            "json": len(TOOLS),
        }
        out = Path(ep.run_dir).parent / "context_sizes.json"
        out.write_text(json.dumps(sizes, indent=1))
        print("\ncontext sizes (approx tokens = chars/4):")
        for k, v in sizes.items():
            print(f"  {k:70s} text {v['text']:5d}  structured {v['json']:5d}")
        assert sizes["wait (no events)"]["text"] < 500, (
            "wait result without events should be well under 500 tokens"
        )
        assert sizes["wait"]["text"] < 900
        for k, v in sizes.items():
            if "budget" in v:
                assert v["text"] <= v["budget"], f"{k}: {v['text']} tokens > budget {v['budget']}"
        assert sizes["get_status"]["text"] < 1000  # AGENTS.md: digest well under ~1k tokens
    finally:
        ep.abort()
