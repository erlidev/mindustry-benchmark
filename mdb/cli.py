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
        print("  Other agents: mdb play <codex|pi|opencode> --model <id> (see docs/playtest.md)")
        print(f"  stdio shim:  mdb mcp-stdio --url {s['mcp_url']} --token {s['token']}")


def declared_setup(args: argparse.Namespace) -> dict[str, Any]:
    """Self-reported setup of a hand-run episode (spec "Fairness": self-run harnesses declare their web setting; the
    result is labelled self-reported). Written to episode.json as ``declared``; a verified row needs an operator re-run."""
    d = {
        k: v
        for k, v in (
            ("model", getattr(args, "model", None)),
            ("harness", getattr(args, "harness", None)),
            ("harness_version", getattr(args, "harness_version", None)),
            ("web", getattr(args, "web", None)),
        )
        if v
    }
    return {"track": "self_reported", **d} if d else {}


def cmd_episode(args: argparse.Namespace) -> int:
    op = _operator(args)
    if args.action == "create":
        body: dict[str, Any] = {"scenario": args.scenario, "seed": args.seed}
        if args.override:
            body["overrides"] = json.loads(args.override)
        declared = declared_setup(args)
        if declared:
            body["info"] = {"declared": declared}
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


def cpu_cores() -> int:
    """CPU cores this process may use: the affinity mask, capped by a cgroup CPU quota (``docker run --cpus``)."""
    try:
        n = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        n = os.cpu_count() or 1
    for quota_file in ("/sys/fs/cgroup/cpu.max",):  # cgroup v2: "<quota> <period>" or "max <period>"
        try:
            quota, period = Path(quota_file).read_text().split()[:2]
            if quota != "max":
                n = min(n, max(1, round(int(quota) / int(period))))
        except (OSError, ValueError):
            pass
    try:  # cgroup v1
        q = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read_text())
        pr = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read_text())
        if q > 0 and pr > 0:
            n = min(n, max(1, round(q / pr)))
    except (OSError, ValueError):
        pass
    return max(1, n)


def max_episodes_arg(value: str) -> int:
    """``--max-episodes`` value: a positive integer or ``auto`` (= :func:`cpu_cores`)."""
    if str(value).strip().lower() == "auto":
        return cpu_cores()
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a number or 'auto', got '{value}'") from None
    if n < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return n


def cmd_serve(args: argparse.Namespace) -> int:
    lobby = None
    if args.spectate:
        from .spectate import start_lobby, stop_lobby

        lobby = start_lobby(args, Path(args.runs).resolve(), public_host=args.lobby_public_host)
    try:
        return _serve(args)
    finally:
        if lobby is not None:
            stop_lobby(lobby)


def _serve(args: argparse.Namespace) -> int:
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
    print(f"episode pool        {args.max_episodes} concurrent episodes (one worker JVM each)")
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
        loop = asyncio.get_running_loop()
        out_lock = asyncio.Lock()
        state: dict[str, str | None] = {"version": None}

        async def emit(obj: Any) -> None:
            async with out_lock:
                sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
                sys.stdout.flush()

        def rpc_error(mid: Any, code: int, msg: str) -> dict[str, Any]:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": msg}}

        async def forward(http: httpx.AsyncClient, msg: Any) -> None:
            hdrs = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
            if state["version"]:
                hdrs["MCP-Protocol-Version"] = state["version"]
            is_req = isinstance(msg, dict) and "method" in msg and "id" in msg
            mid = msg.get("id") if isinstance(msg, dict) else None
            try:
                r = await http.post(args.url, content=json.dumps(msg), headers=hdrs)
            except httpx.HTTPError as e:
                if is_req:
                    await emit(rpc_error(mid, -32603, f"cannot reach {args.url}: {e}"))
                return
            if r.status_code in (202, 204) or not r.content:
                return
            ctype = r.headers.get("content-type", "")
            bodies: list[Any] = []
            if "text/event-stream" in ctype:
                for line in r.text.splitlines():
                    if line.startswith("data:") and line[5:].strip():
                        bodies.append(json.loads(line[5:]))
            else:
                try:
                    bodies.append(r.json())
                except ValueError:
                    if is_req:
                        await emit(
                            rpc_error(mid, -32603, f"HTTP {r.status_code} from {args.url}: {r.text[:200]}")
                        )
                    return
            for b in bodies:
                for m in b if isinstance(b, list) else [b]:
                    if not isinstance(m, dict) or (
                        "result" not in m and "error" not in m and "method" not in m
                    ):
                        if is_req:
                            await emit(
                                rpc_error(
                                    mid, -32603, f"HTTP {r.status_code} from {args.url}: {str(m)[:200]}"
                                )
                            )
                        continue
                    if isinstance(m.get("result"), dict) and isinstance(
                        m["result"].get("protocolVersion"), str
                    ):
                        state["version"] = m["result"]["protocolVersion"]
                    await emit(m)

        async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=600) as http:
            tasks: set[asyncio.Task[None]] = set()
            while True:
                line = await loop.run_in_executor(None, sys.stdin.readline)
                if not line:
                    break
                if not line.strip():
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    await emit(rpc_error(None, -32700, "parse error"))
                    continue
                if isinstance(msg, dict) and msg.get("method") == "initialize":
                    await forward(http, msg)  # settle the revision before anything pipelined behind it
                    continue
                t = asyncio.create_task(forward(http, msg))
                tasks.add(t)
                t.add_done_callback(tasks.discard)
            if tasks:
                await asyncio.gather(*tasks)

    asyncio.run(run())
    return 0


# ---------------------------------------------------------------------------------------------- baselines


def cmd_mapgen(args: argparse.Namespace) -> int:
    """Regenerate the custom lab/attack maps (scenarios/maps/*.msav) with the Java generator (mdb.worker.mapgen.MapGen)."""
    import subprocess

    from .worker_client import ENGINE_ASSETS, ENGINE_JAR, WORKER_JAR, find_java

    cmd = [
        find_java(),
        "-XX:+UseSerialGC",
        "-Xmx512m",
        "-cp",
        os.pathsep.join([str(WORKER_JAR), str(ENGINE_JAR), str(ENGINE_ASSETS)]),
        "mdb.worker.mapgen.MapGen",
        "--out",
        args.out,
    ]
    if args.only:
        cmd += ["--only", args.only]
    return subprocess.call(cmd)


def cmd_baseline(args: argparse.Namespace) -> int:
    from .baselines import run_baseline_cli

    return run_baseline_cli(args)


def add_lobby_options(p: argparse.ArgumentParser, *, public_host_flag: str) -> None:
    """Spectator lobby options, shared by ``mdb spectate`` and ``mdb serve --spectate``."""
    p.add_argument(
        "--lobby-port",
        type=int,
        default=6567,
        help="lobby TCP/UDP port (6567 = the client's LAN discovery port)",
    )
    p.add_argument(
        public_host_flag,
        help="address clients use to reach mirrors (default: this machine's site-local IPv4)",
    )
    p.add_argument(
        "--mirror-speed", type=float, default=1.0, help="initial replay speed of new mirrors (1, 2 or 4)"
    )
    p.add_argument(
        "--idle-exit",
        type=float,
        default=30.0,
        help="seconds after the last spectator left before a mirror stops",
    )
    p.add_argument("--mirror-xmx", default="512m", help="heap of each mirror JVM")
    p.add_argument(
        "--seek-budget",
        type=float,
        default=6.0,
        help="seconds a seek may take replaying exactly (from tick 0 or from here) before it loads the nearest keyframe instead",
    )
    p.add_argument("--debug", action="store_true", help="lobby/mirror debug output")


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
        "--max-episodes",
        type=max_episodes_arg,
        default=os.environ.get("MDB_MAX_EPISODES", "2"),
        help="concurrent episodes (one JVM each): a number, or 'auto' = CPU cores available to this process/container "
        "(default 2, or $MDB_MAX_EPISODES; the Docker image sets auto)",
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
    s.add_argument(
        "--spectate",
        action="store_true",
        help="also run the spectator lobby (`mdb spectate`) on --lobby-port, watching --runs (docs/spectating.md)",
    )
    add_lobby_options(s, public_host_flag="--lobby-public-host")
    s.set_defaults(fn=cmd_serve)

    e = sub.add_parser("episode", help="manage episodes on a running service")
    esub = e.add_subparsers(dest="action", required=True)
    c = esub.add_parser(
        "create", help="create an episode; prints the slot token, MCP URL and a `claude mcp add` command"
    )
    c.add_argument("--scenario", required=True)
    c.add_argument("--seed", type=int, default=0)
    c.add_argument("--override", help='JSON overrides, e.g. \'{"timing": {"max_turns": 50}}\'')
    c.add_argument("--model", help="self-reported: the model that will play (recorded in episode.json)")
    c.add_argument("--harness", help="self-reported: the harness that will play, e.g. claude-code")
    c.add_argument("--harness-version", help="self-reported: that harness's version")
    c.add_argument(
        "--web",
        choices=["off", "on", "unknown"],
        help="self-reported: whether the harness has web access; results are labelled self-reported with this setting",
    )
    esub.add_parser("list")
    for name in ("status", "abort"):
        x = esub.add_parser(name)
        x.add_argument("id")
    x = esub.add_parser("export", help="download the run directory as a zip")
    x.add_argument("id")
    x.add_argument("--out")
    e.set_defaults(fn=cmd_episode)

    from mdb.agents import AGENTS, cmd_play

    play = sub.add_parser(
        "play",
        help="play an existing episode with Codex, Pi, or OpenCode",
        epilog="Pass client settings after --, for example: mdb play pi --model provider/model -- --thinking medium",
    )
    play.add_argument("agent", choices=AGENTS)
    play.add_argument("--url", default=f"http://127.0.0.1:{DEFAULT_PORT}/mcp/v1")
    play.add_argument("--token", help="episode slot token (default: $MDB_SLOT_TOKEN)")
    play.add_argument("--model", help="client model ID; omit to use the client default")
    play.set_defaults(agent_args=[])
    play.set_defaults(fn=cmd_play)

    m = sub.add_parser("mcp-stdio", help="stdio MCP shim forwarding to the HTTP endpoint")
    m.add_argument("--url", required=True)
    m.add_argument("--token")
    m.set_defaults(fn=cmd_mcp_stdio)

    b = sub.add_parser("baseline", help="run the idle or reference bot through the MCP endpoint, in-process")
    b.add_argument("bot", choices=["idle", "reference", "generate"])
    b.add_argument("--scenario", default="survival/ground-zero-15")
    b.add_argument("--seeds", default="0,1,2", help="comma-separated seeds")
    b.add_argument("--set", help="generate: every scenario of this set (e.g. core-v1)")
    b.add_argument("--scenarios", help="generate: comma-separated scenario ids")
    b.add_argument("--bots", default="idle,reference", help="generate: which bots to run")
    b.add_argument("--max-episodes", type=int, default=1)
    b.set_defaults(fn=cmd_baseline)

    mg = sub.add_parser(
        "mapgen", help="regenerate the custom maps of the public pack (scenarios/maps/*.msav)"
    )
    mg.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "scenarios" / "maps"))
    mg.add_argument("--only", help="one map name, e.g. lab-graphite")
    mg.set_defaults(fn=cmd_mapgen)

    r = sub.add_parser("run", help="run a scenario set with the reference harness and write a results bundle")
    r.add_argument(
        "--scenario-set", required=True, help="scenarios/sets/<name>.yaml (e.g. core-v1) or a path"
    )
    r.add_argument(
        "--model", required=True, help="model id from harness/models.yaml (or mock-idle / mock-builder)"
    )
    r.add_argument(
        "--harness", default="reference", help="only 'reference' runs here (Systems track: docs/harness.md)"
    )
    r.add_argument("--seeds", default="5", help="N = seeds 0..N-1 (default 5), or a comma list like 0,3,7")
    r.add_argument("--concurrency", type=int, default=1, help="concurrent episodes = worker JVMs (default 1)")
    r.add_argument("--results", default="results", help="results directory (default ./results)")
    r.add_argument("--name", help="bundle name (default <set>_<model>_<harness>_<time>)")
    r.add_argument("--models-file", help="model config file (default harness/models.yaml)")
    r.set_defaults(fn=lambda a: __import__("mdb.run", fromlist=["cmd_run"]).cmd_run(a))

    rp = sub.add_parser(
        "replay", help="re-simulate an episode from its action log and verify hashes and score"
    )
    rp.add_argument("episode", help="episode id (under --runs) or a run directory")
    rp.add_argument(
        "--from-initial-save",
        action="store_true",
        help="start from initial.msav instead of re-loading the map",
    )
    rp.set_defaults(fn=lambda a: __import__("mdb.replay", fromlist=["cmd_replay"]).cmd_replay(a))

    au = sub.add_parser(
        "audit",
        help="replay a random fraction (default 10%%) of a results bundle's episodes and reject scores that do not reproduce",
    )
    au.add_argument("bundles", nargs="+", help="results/<bundle> directories")
    au.add_argument(
        "--fraction", type=float, default=0.1, help="share of episodes to re-simulate (default 0.1)"
    )
    au.add_argument(
        "--seed", type=int, default=0, help="sampling seed (default 0; the same seed picks the same episodes)"
    )
    au.set_defaults(fn=lambda a: __import__("mdb.replay", fromlist=["cmd_audit"]).cmd_audit(a))

    sp = sub.add_parser(
        "spectate",
        help="spectator lobby: watch live and finished episodes with the official v160.7 client (docs/spectating.md)",
    )
    add_lobby_options(sp, public_host_flag="--public-host")
    sp.set_defaults(fn=lambda a: __import__("mdb.spectate", fromlist=["cmd_spectate"]).cmd_spectate(a))

    cp = sub.add_parser("campaign", help="campaign tools: publish a checkpoint, re-dump the sector presets")
    csub = cp.add_subparsers(dest="campaign_cmd", required=True)
    cc = csub.add_parser(
        "checkpoint",
        help="publish the data directory of a finished campaign episode as scenarios/checkpoints/<name>",
    )
    cc.add_argument("episode", help="episode id (under --runs) or a run directory")
    cc.add_argument("name", help="checkpoint name, e.g. ch1-done")
    cc.add_argument("--description", default="")
    cc.add_argument("--out-root", help="checkpoint root (default scenarios/checkpoints)")
    csub.add_parser(
        "presets", help="World.loadSector on every Serpulo preset -> reference/campaign_presets.json"
    )
    cp.set_defaults(fn=lambda a: __import__("mdb.campaign", fromlist=["cmd_campaign"]).cmd_campaign(a))

    ir = sub.add_parser(
        "import-runs",
        help="turn hand-run episode directories (runs/<id>) into self-reported results bundles for `mdb leaderboard`",
    )
    ir.add_argument("runs", nargs="+", help="runs/<episode> directories of finished episodes")
    ir.add_argument("--results", default="results", help="results directory (default ./results)")
    ir.add_argument("--name", help="bundle name (default self_reported_<model>_<harness>_<time>)")
    ir.add_argument("--model", help="declare/override the model (for episodes created without --model)")
    ir.add_argument("--harness", help="declare/override the harness name")
    ir.add_argument("--harness-version", help="declare/override the harness version")
    ir.add_argument("--web", help="declare/override the web setting, e.g. off|on")
    ir.set_defaults(
        fn=lambda a: __import__("mdb.importruns", fromlist=["cmd_import_runs"]).cmd_import_runs(a)
    )
    lb = sub.add_parser(
        "leaderboard", help="aggregate results bundles: means, 95%% bootstrap CIs, margins, efficiency"
    )
    lb.add_argument("bundles", nargs="+", help="results/<bundle> directories")
    lb.add_argument("--format", choices=["markdown", "json"], default="markdown")
    lb.add_argument("--out", help="also write leaderboard.md and leaderboard.json into this directory")
    lb.add_argument(
        "--include-errors", action="store_true", help="include episodes lost to provider/harness failures"
    )
    lb.set_defaults(
        fn=lambda a: __import__("mdb.leaderboard", fromlist=["cmd_leaderboard"]).cmd_leaderboard(a)
    )

    import sys

    raw = list(sys.argv[1:] if argv is None else argv)
    extra = []
    if "--" in raw:
        split = raw.index("--")
        raw, extra = raw[:split], raw[split + 1 :]
    args = p.parse_args(raw)
    if extra:
        if args.cmd != "play":
            p.error("client flags after -- are supported only by mdb play")
        args.agent_args = extra
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
