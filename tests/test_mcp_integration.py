"""Drive the real MCP endpoint (Streamable HTTP) with the MCP client SDK against a real worker JVM."""

from __future__ import annotations

import asyncio
import io
import sys
import zipfile

import httpx
from mcp_helpers import episode, needs_worker, service, text_of, with_client  # noqa: F401

pytestmark = needs_worker

SPEC_TOOLS = {
    "server_info", "get_briefing", "episode_status", "resign", "wait", "get_status",
    "get_map_info", "observe_region", "find_ores", "list_buildings", "inspect", "list_units", "power_graphs", "wave_info", "minimap",
    "move_unit", "build", "build_line", "build_schematic", "deconstruct", "cancel_plans", "rotate", "configure", "command_units",
    "set_stance", "transfer_items", "team_chat", "ping",
    "write_processor", "link_processor", "read_processor", "validate_mlog", "mlog_reference",
    "notes_read", "notes_write", "api_manual",
}  # fmt: skip


def test_tool_list_has_schemas_and_short_descriptions(service, episode):  # noqa: F811
    async def go(c):
        return (await c.list_tools()).tools

    tools = with_client(service, episode.slots[0].token, go)
    names = {t.name for t in tools}
    assert SPEC_TOOLS <= names
    for t in tools:
        assert t.output_schema and t.output_schema["type"] == "object", t.name
        assert t.input_schema["type"] == "object"
        assert 20 < len(t.description) < 800, (t.name, len(t.description))


def test_unauthorized_requests_get_401(service, episode):  # noqa: F811
    r = httpx.post(
        service.agent_url,
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={"Authorization": "Bearer nope"},
    )
    assert r.status_code == 401
    r = httpx.post(service.agent_url, json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert r.status_code == 401
    # the operator token is not a slot token and the other way round
    r = httpx.get(
        service.operator_url + "/episodes", headers={"Authorization": f"Bearer {episode.slots[0].token}"}
    )
    assert r.status_code == 401


def test_play_a_few_turns_over_mcp(service, episode):  # noqa: F811
    async def go(c):
        out = {}
        out["early"] = await c.call_tool("wait", {"max_ticks": 30})  # before the briefing
        out["brief"] = await c.call_tool("get_briefing", {})
        out["ores"] = await c.call_tool("find_ores", {"item": "copper", "near": [129, 55], "limit": 2})
        out["build"] = await c.call_tool(
            "build",
            {
                "plans": [
                    {"block": "mechanical-drill", "x": 127, "y": 46},
                    {"block": "mechanical-drill", "x": 130, "y": 46},
                ]
            },
        )
        out["line"] = await c.call_tool(
            "build_line", {"block": "conveyor", "from": {"x": 129, "y": 45}, "to": [129, 53]}
        )
        out["bad"] = await c.call_tool("build", {"block": "mechanical-driil", "x": 1, "y": 1})
        out["oob"] = await c.call_tool("build", {"block": "duo", "x": -5, "y": 3})
        out["wait"] = await c.call_tool("wait", {"max_ticks": 300})
        out["bl"] = await c.call_tool("list_buildings", {})
        out["count"] = await c.call_tool("list_buildings", {"detail": "count"})
        out["region"] = await c.call_tool(
            "observe_region", {"x": 120, "y": 40, "w": 20, "h": 16, "layers": ["block", "ore"]}
        )
        out["mini"] = await c.call_tool("minimap", {})
        out["wave"] = await c.call_tool("wave_info", {"n": 2})
        out["units"] = await c.call_tool("list_units", {})
        out["insp"] = await c.call_tool("inspect", {"x": 127, "y": 46})
        out["power"] = await c.call_tool("power_graphs", {})
        out["mlog"] = await c.call_tool(
            "validate_mlog", {"code": "set x 1\njump nowhere always 0 0\nprint x"}
        )
        out["ref"] = await c.call_tool("mlog_reference", {"instruction": "jump"})
        out["manual"] = await c.call_tool("api_manual", {"topic": "timing"})
        out["status"] = await c.call_tool("episode_status", {})
        out["look"] = await c.call_tool("lookup", {"name": "duo"})
        out["look2"] = await c.call_tool("lookup", {"name": "Mechanical Drill"})
        out["look3"] = await c.call_tool("lookup", {"name": "dagr"})
        return out

    o = with_client(service, episode.slots[0].token, go)
    assert o["early"].is_error and o["early"].structured_content["error"]["code"] == "briefing_required"
    assert not o["brief"].is_error and "waves" in text_of(o["brief"])
    assert o["ores"].structured_content["clusters"][0]["item"] == "copper"
    assert o["build"].structured_content["queued"] == 2 and o["build"].structured_content["ids"] == "p1-p2"
    assert o["line"].structured_content["queued"] == 1
    assert o["bad"].is_error and o["bad"].structured_content["error"]["did_you_mean"][0] == "mechanical-drill"
    assert o["oob"].is_error and o["oob"].structured_content["error"]["code"] == "out_of_bounds"
    w = o["wait"].structured_content
    assert w["advanced"] == 300 and w["applied"] == 3 and "dropped" not in w
    assert "pending" not in w
    bl = o["bl"].structured_content
    assert bl["runs"][0]["block"] == "conveyor" and bl["runs"][0]["n"] == 9
    assert o["count"].structured_content["by_block"]["mechanical-drill"] == 2
    region = o["region"].structured_content
    assert len(region["block"]["rows"]) == 16 and all(len(r) == 20 for r in region["block"]["rows"])
    assert any(getattr(c, "type", "") == "image" and c.mime_type == "image/png" for c in o["mini"].content)
    assert o["wave"].structured_content["waves"][0]["groups"]
    assert o["units"].structured_content["total"] >= 1
    assert o["insp"].structured_content
    assert o["power"].structured_content["graphs"] == []
    bad = o["mlog"].structured_content
    assert not bad["ok"] and bad["errors"][0]["line"] == 2
    assert "jump" in text_of(o["ref"])
    assert o["manual"].structured_content["topic"] == "timing"
    assert o["status"].structured_content["tick"] == 300
    assert (
        o["build"].structured_content["footprint"]["mechanical-drill"].startswith("origin is the bottom-left")
    )
    look = o["look"].structured_content
    assert look["range_tiles"] > 5 and any(a["ammo"] == "copper" and a["dps"] > 20 for a in look["ammo"])
    assert (
        o["look2"].structured_content["size"] == 2 and o["look2"].structured_content["cost"]["copper"] == 12
    )
    assert o["look3"].is_error and "dagger" in text_of(o["look3"])
    # the text rendering is terse prose/tables, never a JSON dump
    assert not text_of(o["wait"]).lstrip().startswith("{")
    assert "tick 300" in text_of(o["wait"])


def test_reconnect_with_same_token_resumes(service, episode):  # noqa: F811
    async def first(c):
        await c.call_tool("get_briefing", {})
        await c.call_tool("notes_write", {"text": "remember"})
        await c.call_tool("wait", {"max_ticks": 120})

    async def second(c):
        return await c.call_tool("get_status", {})

    tok = episode.slots[0].token
    with_client(service, tok, first)
    r = with_client(service, tok, second)
    assert r.structured_content["tick"] == 120 and r.structured_content["notes"] == "remember"


def test_operator_api_create_list_abort_export(service):  # noqa: F811
    h = {"Authorization": f"Bearer {service.op_token}"}
    r = httpx.post(
        service.operator_url + "/episodes",
        json={"scenario": "survival/ground-zero-15", "seed": 3},
        headers=h,
        timeout=60,
    )
    assert r.status_code == 200, r.text
    d = r.json()
    slot = d["slots"][0]
    assert slot["mcp_url"].endswith("/mcp/v1") and slot["claude_mcp_add"].startswith(
        "claude mcp add --transport http "
    )
    assert slot["token"] in slot["claude_mcp_add"]
    listed = httpx.get(service.operator_url + "/episodes", headers=h).json()["episodes"]
    assert any(e["id"] == d["id"] for e in listed)
    r = httpx.get(f"{service.operator_url}/episodes/{d['id']}/export", headers=h)
    assert r.status_code == 409  # still running
    r = httpx.post(f"{service.operator_url}/episodes/{d['id']}/abort", headers=h, timeout=30)
    assert r.json()["phase"] == "recycled"
    r = httpx.get(f"{service.operator_url}/episodes/{d['id']}/export", headers=h)
    assert r.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert any(n.endswith("metrics.json") for n in names) and any(n.endswith("episode.json") for n in names)
    assert not any("/data/" in n for n in names)
    bad = httpx.post(
        service.operator_url + "/episodes", json={"scenario": "survival/ground-zero-1"}, headers=h
    )
    assert bad.status_code == 400 and "did you mean" in bad.json()["error"]["msg"]


def test_stdio_shim_forwards(service, episode):  # noqa: F811
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    async def go():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mdb", "mcp-stdio", "--url", service.agent_url, "--token", episode.slots[0].token],
        )
        async with Client(params) as c:
            tools = await c.list_tools()
            r = await c.call_tool("server_info", {})
            return len(tools.tools), r

    n, r = asyncio.run(go())
    assert n >= 36 and r.structured_content["engine"]["version"] == "160.7"
