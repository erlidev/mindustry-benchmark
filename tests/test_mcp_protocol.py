"""MCP protocol surface against a fake worker (no JVM): pinned vs latest protocol modes, tool annotations, resources, list size.

Policy (docs/STATUS.md "MCP protocol: standardized"): by default (``pinned``) every client gets exactly MCP 2025-06-18 over
stateless Streamable HTTP, whatever it asks for; clients that cannot speak it get a clear error. ``--mcp-protocol latest``
(tested here too) negotiates whatever the client asks for, incl. stateless 2026-07-28 with cache hints.
Nothing here relies on notifications, sampling, elicitation or Tasks.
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
from mdb.mcp_protocol import PINNED_VERSION
from mdb.mcp_resources import TEMPLATES, fixed_resources, resolve
from mdb.server import Service, mcp_tools
from mdb.tools import TOOL_BY_NAME, TOOLS

# Ceiling for the whole tools/list payload as sent on the wire (tokens ~ chars / 4). Measured 4.5k after the trim
# (7.0k before: docs/STATUS.md); raise only with a reason. 5000 since the eight game-reference tools (reference_index,
# read_manual, lookup, list_content, search_reference, recipe_graph, compare, rules_summary: about 60 tokens each).
TOOL_LIST_CEILING_TOKENS = 10000


def _make_service(mode: str):
    mgr = EpisodeManager(Path(tempfile.mkdtemp()), max_active=2, worker_factory=lambda d: FakeWorker(d))
    s = Service(mgr, port=free_port(), operator_port=free_port(), protocol=mode)
    s.start_in_thread()
    ep = mgr.create("survival/ground-zero-15", 3)
    s.token = ep.slots[0].token  # type: ignore[attr-defined]
    s.ep = ep  # type: ignore[attr-defined]
    return s


@pytest.fixture(scope="module")
def svc():
    """The default service: protocol mode ``pinned``."""
    s = _make_service("pinned")
    yield s
    s.stop()


@pytest.fixture(scope="module")
def svc_latest():
    s = _make_service("latest")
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


HDR = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def raw(svc: Service, body: dict, version: str | None = None, token: str | None = None) -> httpx.Response:
    h = {**HDR, "Authorization": f"Bearer {token or svc.token}"}
    if version:
        h["MCP-Protocol-Version"] = version
    return httpx.post(svc.agent_url, json=body, headers=h)


def init_body(version: str, mid: int = 1) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": mid,
        "method": "initialize",
        "params": {
            "protocolVersion": version,
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "0"},
        },
    }


def rpc(method: str, params: dict | None = None, mid: int = 2) -> dict:
    d: dict = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params is not None:
        d["params"] = params
    return d


# ----------------------------------------------------------------------------------------------- default (pinned)


@pytest.mark.parametrize("asked", ["2025-06-18", "2025-11-25", "2026-07-28", "2099-01-01", "garbage"])
def test_pinned_answers_pinned_revision_to_any_newer_client(svc, asked):
    r = raw(svc, init_body(asked))
    assert r.status_code == 200
    assert r.json()["result"]["protocolVersion"] == PINNED_VERSION
    assert "mcp-session-id" not in r.headers  # stateless: no session to track
    assert "tools" in r.json()["result"]["capabilities"]


@pytest.mark.parametrize("asked", ["2024-11-05", "2025-03-26"])
def test_pinned_rejects_older_clients_with_a_clear_error(svc, asked):
    r = raw(svc, init_body(asked))
    err = r.json()["error"]
    assert PINNED_VERSION in err["message"] and asked in err["message"]
    assert err["data"] == {"supported": [PINNED_VERSION], "requested": asked}


def test_pinned_refuses_stateless_2026_requests_and_foreign_headers(svc):
    for body in (
        rpc("server/discover", {"protocolVersion": "2026-07-28"}),
        rpc("tools/list", {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}}),
    ):
        r = raw(svc, body)
        assert r.status_code == 400 and r.json()["error"]["code"] == -32022
        assert r.json()["error"]["data"]["supported"] == [PINNED_VERSION]
    for v in ("2025-11-25", "2026-07-28", "2025-03-26"):
        r = raw(svc, rpc("tools/list"), version=v)
        assert r.status_code == 400 and PINNED_VERSION in r.json()["error"]["message"]
    for v in (None, PINNED_VERSION):  # header absent (older client habit) or correct: served
        assert len(raw(svc, rpc("tools/list"), version=v).json()["result"]["tools"]) == len(TOOLS)


def test_pinned_responses_carry_nothing_newer_than_the_pinned_revision(svc):
    tl = raw(svc, rpc("tools/list"), version=PINNED_VERSION).json()["result"]
    assert not {"ttlMs", "cacheScope", "resultType"} & set(tl)
    assert all(
        "annotations" in t and "outputSchema" in t for t in tl["tools"]
    )  # 2025-03-26 / 2025-06-18 features
    call = raw(
        svc, rpc("tools/call", {"name": "api_manual", "arguments": {}}), version=PINNED_VERSION
    ).json()["result"]
    assert (
        not {"resultType"} & set(call) and call["structuredContent"] and call["content"][0]["type"] == "text"
    )
    res = raw(svc, rpc("resources/list"), version=PINNED_VERSION).json()["result"]
    assert not {"ttlMs", "cacheScope"} & set(res)


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_pinned_sdk_clients_all_land_on_the_pinned_revision(svc, mode):
    async def go(c):
        tools = (await c.list_tools()).tools
        r = await c.call_tool("server_info", {})
        bad = await c.call_tool("build", {"block": "mechanical-driil", "x": 1, "y": 1})
        return c.protocol_version, tools, r, bad

    version, tools, r, bad = run_client(svc, mode, go)
    assert version == PINNED_VERSION
    assert len(tools) == len(TOOLS) and all(t.annotations is not None for t in tools)
    assert not r.is_error and r.structured_content["mcp_protocol"]["revision"] == PINNED_VERSION
    assert bad.is_error


def test_pinned_modern_only_client_gets_a_clear_error(svc):
    async def go(c):
        return await c.list_tools()

    with pytest.raises(Exception) as ei:  # noqa: PT011
        run_client(svc, "2026-07-28", go)
    assert "-32022" in repr(ei.value) and PINNED_VERSION in repr(ei.value)  # nested in an ExceptionGroup


def _stdio_call(svc: Service, mode: str, fn):
    import sys

    from mcp.client.stdio import StdioServerParameters, stdio_client

    async def go():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mdb", "mcp-stdio", "--url", svc.agent_url, "--token", svc.token],
        )
        async with Client(stdio_client(params), mode=mode) as c:
            return await fn(c)

    return asyncio.run(go())


def test_pinned_every_client_sees_identical_tools_and_results(svc):
    """Raw HTTP, SDK auto/legacy over HTTP and over the stdio shim: byte-identical tool list and tool results."""

    async def go(c):
        tools = [t.model_dump(by_alias=True, exclude_none=True) for t in (await c.list_tools()).tools]
        man = await c.call_tool("api_manual", {"topic": "timing"})
        look = await c.call_tool("api_manual", {})
        return {
            "version": c.protocol_version,
            "tools": json.dumps(tools, sort_keys=True),
            "manual": (man.content[0].text, json.dumps(man.structured_content, sort_keys=True)),
            "lookup": (look.content[0].text, json.dumps(look.structured_content, sort_keys=True)),
        }

    seen = {
        "http-auto": run_client(svc, "auto", go),
        "http-legacy": run_client(svc, "legacy", go),
        "stdio-auto": _stdio_call(svc, "auto", go),
        "stdio-legacy": _stdio_call(svc, "legacy", go),
    }
    base = seen["http-auto"]
    assert base["version"] == PINNED_VERSION
    for name, got in seen.items():
        assert got == base, name
    r = raw(svc, rpc("tools/list"), version=PINNED_VERSION).json()["result"]["tools"]
    assert json.dumps(r, sort_keys=True) != "" and [t["name"] for t in r] == [
        t["name"] for t in json.loads(base["tools"])
    ]


def test_negotiated_revision_is_recorded_in_episode_json_metrics_and_server_info():
    svc = _make_service("pinned")  # own service: the episode is aborted at the end
    raw(svc, init_body("2025-11-25"))
    ep = svc.ep
    assert ep.mcp_protocol_info()["negotiated"] == {"0": [PINNED_VERSION]}
    ej = json.loads((ep.run_dir / "episode.json").read_text())
    assert ej["mcp_protocol"]["mode"] == "pinned" and ej["mcp_protocol"]["revision"] == PINNED_VERSION
    assert ej["mcp_protocol"]["negotiated"] == {"0": [PINNED_VERSION]}
    si = raw(svc, rpc("tools/call", {"name": "server_info", "arguments": {}}), version=PINNED_VERSION).json()[
        "result"
    ]
    assert si["structuredContent"]["mcp_protocol"]["negotiated"] == {"0": [PINNED_VERSION]}
    ep.abort("test")
    m = json.loads((ep.run_dir / "metrics.json").read_text())
    assert (
        m["mcp_protocol"]["negotiated"] == {"0": [PINNED_VERSION]} and m["mcp_protocol"]["mode"] == "pinned"
    )


# ----------------------------------------------------------------------------------------------- latest (toggle)


@pytest.mark.parametrize(
    "mode,expected", [("auto", "2026-07-28"), ("legacy", "2025-11-25"), ("2026-07-28", "2026-07-28")]
)
def test_latest_client_modes_negotiate_their_newest(svc_latest, mode, expected):
    async def go(c):
        tools = (await c.list_tools()).tools
        r = await c.call_tool("server_info", {})
        return c.protocol_version, tools, r

    version, tools, r = run_client(svc_latest, mode, go)
    assert version == expected and len(tools) == len(TOOLS)
    assert not r.is_error and r.structured_content["mcp_protocol"]["mode"] == "latest"


@pytest.mark.parametrize("version", ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"])
def test_latest_raw_initialize_older_revisions_echo(svc_latest, version):
    r = raw(svc_latest, init_body(version))
    assert r.status_code == 200 and r.json()["result"]["protocolVersion"] == version
    assert "tools" in r.json()["result"]["capabilities"]
    tl = raw(svc_latest, rpc("tools/list"), version=version).json()
    assert len(tl["result"]["tools"]) == len(TOOLS)  # no session needed


def test_latest_carries_cache_hints_and_records_every_revision(svc_latest):
    async def go(c):
        return await c.list_tools()

    t = run_client(svc_latest, "auto", go)
    assert t.ttl_ms == 3_600_000 and t.cache_scope == "private"
    run_client(svc_latest, "legacy", go)
    got = svc_latest.ep.mcp_protocol_info()
    assert got["mode"] == "latest" and "revision" not in got
    assert {"2026-07-28", "2025-11-25"} <= set(got["negotiated"]["0"])


# ----------------------------------------------------------------------------------------------- both modes


def test_tool_results_identical_in_both_modes(svc, svc_latest):
    def call(s, name, args):
        h = PINNED_VERSION
        return raw(s, rpc("tools/call", {"name": name, "arguments": args}), version=h).json()["result"]

    for name, args in (
        ("api_manual", {"topic": "timing"}),
        ("lookup", {"name": "duo"}),
        ("get_briefing", {}),
    ):
        assert call(svc, name, args) == call(svc_latest, name, args)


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


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_stdio_shim_forwards_tools_and_resources(svc, mode):
    async def go(c):
        tools = (await c.list_tools()).tools
        r = await c.call_tool("server_info", {})
        res = await c.read_resource("mdb://manual/timing")
        return tools, r, res

    tools, r, res = _stdio_call(svc, mode, go)
    assert len(tools) == len(TOOLS) and not r.is_error
    assert res.contents[0].text
