"""Operator CLI: ``mdb serve``, ``mdb episode ...``, ``mdb mcp-stdio``, ``mdb baseline``, ``mdb run``, ``mdb replay``, ``mdb leaderboard``."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

import httpx

from .manager import DEFAULT_RUNS, EpisodeManager
from .mcp_protocol import DEFAULT_MODE, MODES, PINNED_VERSION, describe
from .server import OPERATOR_PREFIX, Service, claude_add_command

DEFAULT_PORT = 8750
DEFAULT_OP_PORT = 8751


# ---------------------------------------------------------------------------------------------- operator client


class Operator:
    def __init__(self, url: str, token: str):
        self.url = url.rstrip("/")
        self.http = httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=120)

    def req(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            r = self.http.request(method, f"{self.url}{path}", **kw)
        except httpx.ConnectError:
            sys.exit(f"cannot reach the operator API at {self.url}; is `mdb serve` running?")
        if r.status_code >= 400:
            try:
                e = r.json()["error"]
                sys.exit(
                    f"error {e.get('code')}: {e.get('msg')}"
                    + (f" (did you mean {', '.join(e['did_you_mean'])}?)" if e.get("did_you_mean") else "")
                )
            except (ValueError, KeyError):
                sys.exit(f"HTTP {r.status_code}: {r.text[:300]}")
        return r


def _operator(args: argparse.Namespace) -> Operator:
    runs = Path(args.runs)
    token = args.operator_token or os.environ.get("MDB_OPERATOR_TOKEN")
    if not token:
        f = runs / ".operator_token"
        if not f.is_file():
            sys.exit(f"no operator token: start `mdb serve` (creates {f}) or set MDB_OPERATOR_TOKEN")
        token = f.read_text().strip()
    url = (
        args.operator_url
        or os.environ.get("MDB_OPERATOR_URL")
        or f"http://127.0.0.1:{DEFAULT_OP_PORT}{OPERATOR_PREFIX}"
    )
    return Operator(url, token)


def print_episode_created(d: dict[str, Any]) -> None:
    print(f"episode  {d['id']}   scenario {d['scenario']}   seed {d['seed']}   phase {d['phase']}")
    print(f"run dir  {d['run_dir']}")
    for s in d["slots"]:
        print(f"\nslot {s['index']} ({s['team']}, {s['role']})")
        print(f"  MCP URL     {s['mcp_url']}")
        print(f"  slot token  {s['token']}")
        print("  Claude Code:")
        print(f"    {s['claude_mcp_add']}")
        print(f"  stdio shim:  mdb mcp-stdio --url {s['mcp_url']} --token {s['token']}")


def cmd_episode(args: argparse.Namespace) -> int:
    op = _operator(args)
    if args.action == "create":
        body: dict[str, Any] = {"scenario": args.scenario, "seed": args.seed}
        if args.override:
            body["overrides"] = json.loads(args.override)
        print_episode_created(op.req("POST", "/episodes", json=body).json())
    elif args.action == "list":
        eps = op.req("GET", "/episodes").json()["episodes"]
        if not eps:
            print("no episodes")
        for e in eps:
            sc = e.get("score") or {}
            print(
                f"{e['id']:44} {e['phase']:20} tick {e['tick']:>6} wave {e['wave']:>2} {e.get('finish_reason') or '':14} "
                + (f"waves_survived {sc.get('raw')}" if sc else "")
            )
    elif args.action == "status":
        print(json.dumps(op.req("GET", f"/episodes/{args.id}", params={"tokens": 1}).json(), indent=2))
    elif args.action == "abort":
        e = op.req("POST", f"/episodes/{args.id}/abort").json()
        print(f"aborted {e['id']}: {e['phase']} score {e.get('score')}")
    elif args.action == "export":
        r = op.req("GET", f"/episodes/{args.id}/export")
        out = Path(args.out or f"{args.id}.zip")
        out.write_bytes(r.content)
        print(f"wrote {out} ({len(r.content)} bytes)")
    return 0


# ---------------------------------------------------------------------------------------------- serve


def cmd_serve(args: argparse.Namespace) -> int:
    sys.stdout.reconfigure(line_buffering=True)  # type: ignore[union-attr]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    mgr = EpisodeManager(args.runs, max_active=args.max_episodes)
    svc = Service(
        mgr,
        host=args.host,
        port=args.port,
        operator_port=args.operator_port,
        public_host=args.public_host,
        protocol=args.mcp_protocol,
    )
    print(f"MCP protocol        {describe(args.mcp_protocol)}")
    print(f"agent MCP endpoint  {svc.agent_url}   (Authorization: Bearer <slot token>)")
    print(f"operator API        {svc.operator_url}   token file {Path(args.runs) / '.operator_token'}")
    if args.episode:
        # create after the servers are up so the printed command is usable straight away
        svc.start_in_thread()
        for _ in range(args.count):
            ep = mgr.create(args.episode, args.seed)
            print_episode_created(
                {
                    **ep.summary(),
                    "slots": [
                        {
                            "index": s.index,
                            "team": s.team,
                            "role": s.role,
                            "token": s.token,
                            "mcp_url": svc.agent_url,
                            "claude_mcp_add": claude_add_command("mindustry", svc.agent_url, s.token),
                        }
                        for s in ep.slots
                    ],
                }
            )
        print("\nserving; Ctrl-C to stop")
        try:
            import time

            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        finally:
            svc.stop()
        return 0
    try:
        asyncio.run(svc.serve())
    except KeyboardInterrupt:
        pass
    return 0


# ---------------------------------------------------------------------------------------------- stdio shim


def cmd_mcp_stdio(args: argparse.Namespace) -> int:
    """Forward newline-delimited JSON-RPC from stdio to the HTTP endpoint, byte-transparently.

    No MCP SDK in the middle: the endpoint itself pins the protocol revision (mdb.mcp_protocol), so the shim only copies
    messages and adds the ``MCP-Protocol-Version`` header the endpoint's initialize answer announced. The shim therefore
    behaves identically to a direct HTTP client in both protocol modes.
    """
    token = args.token or os.environ.get("MDB_SLOT_TOKEN")
    if not token:
        sys.exit("--token (or MDB_SLOT_TOKEN) is required")

    async def run() -> None:
        http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=httpx2.Timeout(600))
        async with Client(streamable_http_client(args.url, http_client=http)) as upstream:

            async def on_list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
                return types.ListToolsResult(tools=(await upstream.list_tools()).tools)

            async def on_call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
                return await upstream.call_tool(params.name, dict(params.arguments or {}))

            async def on_list_resources(ctx: Any, params: Any) -> types.ListResourcesResult:
                return types.ListResourcesResult(resources=(await upstream.list_resources()).resources)

            async def on_list_resource_templates(ctx: Any, params: Any) -> types.ListResourceTemplatesResult:
                tmpl = (await upstream.list_resource_templates()).resource_templates
                return types.ListResourceTemplatesResult(resource_templates=tmpl)

            async def on_read_resource(ctx: Any, params: types.ReadResourceRequestParams) -> Any:
                return types.ReadResourceResult(contents=(await upstream.read_resource(params.uri)).contents)

            init = upstream.initialize_result if hasattr(upstream, "initialize_result") else None
            instr = getattr(init, "instructions", None)
            server = Server(
                "mindustry-benchmark-stdio",
                instructions=instr,
                on_list_tools=on_list_tools,
                on_call_tool=on_call_tool,
                on_list_resources=on_list_resources,
                on_list_resource_templates=on_list_resource_templates,
                on_read_resource=on_read_resource,
            )
            async with stdio_server() as (r, w):
                await server.run(r, w, server.create_initialization_options())

    anyio.run(run)
    return 0


# ---------------------------------------------------------------------------------------------- baselines


def cmd_baseline(args: argparse.Namespace) -> int:
    from .baselines import run_baseline_cli

    return run_baseline_cli(args)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="mdb", description="Mindustry LLM benchmark: game API service and operator CLI"
    )
    p.add_argument("--runs", default=str(DEFAULT_RUNS), help="runs directory (default ./runs)")
    p.add_argument(
        "--operator-url",
        help=f"operator API url (default http://127.0.0.1:{DEFAULT_OP_PORT}{OPERATOR_PREFIX})",
    )
    p.add_argument(
        "--operator-token", help="operator token (default: $MDB_OPERATOR_TOKEN or <runs>/.operator_token)"
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="run the game API service: MCP endpoint + operator API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=DEFAULT_PORT, help="agent MCP port")
    s.add_argument("--operator-port", type=int, default=DEFAULT_OP_PORT)
    s.add_argument("--public-host", help="host name to print in MCP URLs (default: --host)")
    s.add_argument(
        "--max-episodes", type=int, default=2, help="concurrent episodes (one JVM each; default 2)"
    )
    s.add_argument(
        "--mcp-protocol",
        choices=MODES,
        default=os.environ.get("MDB_MCP_PROTOCOL", DEFAULT_MODE),
        help=f"pinned (default): every client gets MCP {PINNED_VERSION}, nothing newer; latest: negotiate whatever "
        "the client asks for incl. stateless 2026-07-28 and cache hints (not comparable across harnesses)",
    )
    s.add_argument("--episode", help="also create this scenario at startup and print the connection details")
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--count", type=int, default=1)
    s.set_defaults(fn=cmd_serve)

    e = sub.add_parser("episode", help="manage episodes on a running service")
    esub = e.add_subparsers(dest="action", required=True)
    c = esub.add_parser(
        "create", help="create an episode; prints the slot token, MCP URL and a `claude mcp add` command"
    )
    c.add_argument("--scenario", required=True)
    c.add_argument("--seed", type=int, default=0)
    c.add_argument("--override", help='JSON overrides, e.g. \'{"timing": {"max_turns": 50}}\'')
    esub.add_parser("list")
    for name in ("status", "abort"):
        x = esub.add_parser(name)
        x.add_argument("id")
    x = esub.add_parser("export", help="download the run directory as a zip")
    x.add_argument("id")
    x.add_argument("--out")
    e.set_defaults(fn=cmd_episode)

    m = sub.add_parser("mcp-stdio", help="stdio MCP shim forwarding to the HTTP endpoint")
    m.add_argument("--url", required=True)
    m.add_argument("--token")
    m.set_defaults(fn=cmd_mcp_stdio)

    b = sub.add_parser("baseline", help="run the idle or reference bot through the MCP endpoint, in-process")
    b.add_argument("bot", choices=["idle", "reference"])
    b.add_argument("--scenario", default="survival/ground-zero-15")
    b.add_argument("--seeds", default="0,1,2", help="comma-separated seeds")
    b.add_argument("--max-episodes", type=int, default=1)
    b.set_defaults(fn=cmd_baseline)

    r = sub.add_parser("run", help="run a scenario set with the reference harness and write a results bundle")
    r.add_argument("--scenario-set", required=True, help="scenarios/sets/<name>.yaml (e.g. core-v1) or a path")
    r.add_argument("--model", required=True, help="model id from harness/models.yaml (or mock-idle / mock-builder)")
    r.add_argument("--harness", default="reference", help="only 'reference' runs here (Systems track: docs/harness.md)")
    r.add_argument("--seeds", default="5", help="N = seeds 0..N-1 (default 5), or a comma list like 0,3,7")
    r.add_argument("--concurrency", type=int, default=1, help="concurrent episodes = worker JVMs (default 1)")
    r.add_argument("--results", default="results", help="results directory (default ./results)")
    r.add_argument("--name", help="bundle name (default <set>_<model>_<harness>_<time>)")
    r.add_argument("--models-file", help="model config file (default harness/models.yaml)")
    r.set_defaults(fn=lambda a: __import__("mdb.run", fromlist=["cmd_run"]).cmd_run(a))

    rp = sub.add_parser("replay", help="re-simulate an episode from its action log and verify hashes and score")
    rp.add_argument("episode", help="episode id (under --runs) or a run directory")
    rp.add_argument("--from-initial-save", action="store_true", help="start from initial.msav instead of re-loading the map")
    rp.set_defaults(fn=lambda a: __import__("mdb.replay", fromlist=["cmd_replay"]).cmd_replay(a))

    lb = sub.add_parser("leaderboard", help="aggregate results bundles: means, 95%% bootstrap CIs, margins, efficiency")
    lb.add_argument("bundles", nargs="+", help="results/<bundle> directories")
    lb.add_argument("--format", choices=["markdown", "json"], default="markdown")
    lb.add_argument("--out", help="also write leaderboard.md and leaderboard.json into this directory")
    lb.add_argument("--include-errors", action="store_true", help="include episodes lost to provider/harness failures")
    lb.set_defaults(fn=lambda a: __import__("mdb.leaderboard", fromlist=["cmd_leaderboard"]).cmd_leaderboard(a))

    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
