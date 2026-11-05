"""MCP protocol surface against a fake worker (no JVM): negotiated revisions, tool annotations, resources, list size.

Policy (docs/STATUS.md "MCP protocol"): the endpoint speaks the newest revision (2026-07-28, stateless) and still answers
`initialize` handshakes for 2024-11-05 .. 2025-11-25. Nothing here relies on notifications, sampling, elicitation or Tasks.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

import httpx
import httpx2
import pytest
from fake_worker import FakeWorker
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp_helpers import free_port

from mdb.manager import EpisodeManager
from mdb.mcp_resources import TEMPLATES, fixed_resources, resolve
from mdb.server import Service, mcp_tools
from mdb.tools import TOOL_BY_NAME, TOOLS

# Ceiling for the whole tools/list payload as sent on the wire (tokens ~ chars / 4). Measured 4.5k after the trim
# (7.0k before: docs/STATUS.md); raise only with a reason.
TOOL_LIST_CEILING_TOKENS = 4700


@pytest.fixture(scope="module")
def svc():
    mgr = EpisodeManager(Path(tempfile.mkdtemp()), max_active=2, worker_factory=lambda d: FakeWorker(d))
    s = Service(mgr, port=free_port(), operator_port=free_port())
    s.start_in_thread()
    ep = mgr.create("survival/ground-zero-15", 3)
    s.token = ep.slots[0].token  # type: ignore[attr-defined]
    yield s
    s.stop()


def run_client(svc: Service, mode: str, fn):
    async def go():
        http = httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {svc.token}"}, timeout=httpx2.Timeout(60)
        )
        async with Client(streamable_http_client(svc.agent_url, http_client=http), mode=mode) as c:
            return await fn(c)

    return asyncio.run(go())


def test_tool_list_size_ceiling():
    d = [t.model_dump(by_alias=True, exclude_none=True) for t in mcp_tools()]
    tokens = len(json.dumps(d, separators=(",", ":"))) // 4
    assert tokens <= TOOL_LIST_CEILING_TOKENS, (
        f"tools/list is {tokens} tokens (ceiling {TOOL_LIST_CEILING_TOKENS})"
    )


def test_wire_schemas_are_compact_but_service_validates_strictly():
    wire = {t.name: t for t in mcp_tools()}
    assert set(wire) == {t.name for t in TOOLS}
    for t in TOOLS:
        assert t.input_schema.get("additionalProperties") is False  # service-side validation stays strict
        assert "additionalProperties" not in json.dumps(wire[t.name].input_schema)
        assert wire[t.name].output_schema["type"] == "object"


def test_annotations():
    ann = {t.name: t.annotations for t in mcp_tools()}
    for name in ("get_status", "observe_region", "api_manual", "lookup", "list_buildings"):
        assert ann[name].read_only_hint is True
    for name in ("build", "wait", "configure"):
        assert not ann[name].read_only_hint and ann[name].destructive_hint is False
    assert ann["resign"].destructive_hint is None and ann["deconstruct"].destructive_hint is None
    assert all(a is not None for a in ann.values())


@pytest.mark.parametrize(
    "mode,expected", [("auto", "2026-07-28"), ("legacy", "2025-11-25"), ("2026-07-28", "2026-07-28")]
)
def test_client_modes_negotiate_and_call(svc, mode, expected):
    async def go(c):
        tools = (await c.list_tools()).tools
        r = await c.call_tool("server_info", {})
        bad = await c.call_tool("build", {"block": "mechanical-driil", "x": 1, "y": 1})
        return tools, r, bad

    tools, r, bad = run_client(svc, mode, go)
    assert len(tools) == len(TOOLS)
    assert all(t.annotations is not None for t in tools)
    assert not r.is_error and r.structured_content is not None
    assert bad.is_error
    from mcp_types import version

    assert expected in version.KNOWN_PROTOCOL_VERSIONS


@pytest.mark.parametrize("version", ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"])
def test_raw_initialize_older_revisions(svc, version):
    h = {
        "Authorization": f"Bearer {svc.token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": version,
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "0"},
        },
    }
    r = httpx.post(svc.agent_url, json=body, headers=h)
    assert r.status_code == 200
    res = r.json()["result"]
    assert res["protocolVersion"] == version
    assert "tools" in res["capabilities"]
    # tools/list and a call work on the old revision without a session
    h2 = {**h, "MCP-Protocol-Version": version}
    tl = httpx.post(
        svc.agent_url, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=h2
    ).json()
    assert len(tl["result"]["tools"]) == len(TOOLS)


def test_resources_mirror_tools(svc):
    async def go(c):
        res = (await c.list_resources()).resources
        tmpl = (await c.list_resource_templates()).resource_templates
        reads = {}
        for r in res:
            reads[str(r.uri)] = (await c.read_resource(str(r.uri))).contents[0].text
        reads["mdb://manual/timing"] = (await c.read_resource("mdb://manual/timing")).contents[0].text
        tool = await c.call_tool("api_manual", {"topic": "timing"})
        look = await c.read_resource("mdb://lookup/duo")
        return res, tmpl, reads, tool.content[0].text, look.contents[0].text

    res, tmpl, reads, tool_text, look_text = run_client(svc, "auto", go)
    assert {str(r.uri) for r in res} == {u for u, *_ in fixed_resources()}
    assert len(tmpl) == len(TEMPLATES)
    assert reads["mdb://manual/timing"] == tool_text  # same text as the tool
    assert look_text
    for uri, _n, _d, tool, args in fixed_resources():
        assert tool in TOOL_BY_NAME and resolve(uri) == (tool, args)  # every resource has a tool equivalent
    for t in TEMPLATES:
        assert t.tool in TOOL_BY_NAME and t.arg in TOOL_BY_NAME[t.tool].input_schema["properties"]


def test_unknown_resource_and_missing_token(svc):
    async def go(c):
        try:
            await c.read_resource("mdb://nope")
        except Exception as e:  # noqa: BLE001
            return str(e)
        return ""

    assert "unknown resource" in run_client(svc, "auto", go)
    r = httpx.post(svc.agent_url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401


def test_tools_list_carries_cache_hints(svc):
    async def go(c):
        return await c.list_tools()

    t = run_client(svc, "auto", go)
    assert t.ttl_ms == 3_600_000 and t.cache_scope == "private"


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_stdio_shim_forwards_tools_and_resources(svc, mode):
    import sys

    from mcp.client.stdio import StdioServerParameters, stdio_client

    async def go():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mdb", "mcp-stdio", "--url", svc.agent_url, "--token", svc.token],
        )
        async with Client(stdio_client(params), mode=mode) as c:
            tools = (await c.list_tools()).tools
            r = await c.call_tool("server_info", {})
            res = await c.read_resource("mdb://manual/timing")
            return tools, r, res

    tools, r, res = asyncio.run(go())
    assert len(tools) == len(TOOLS) and not r.is_error
    assert res.contents[0].text
