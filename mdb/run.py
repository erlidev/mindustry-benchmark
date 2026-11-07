"""``mdb run``: scenario sets, running the reference harness over (scenario x seed), results bundles.

A *scenario set* is a YAML list under ``scenarios/sets/`` (``id``, ``title``, ``scenarios``: ids, or mappings with
``scenario`` and optional ``overrides``). A *results bundle* (``results/<bundle>/``) holds the harness and model config, one
row per episode (score + efficiency metrics, a link to ``runs/<episode>/``) and a copy of each episode's ``metrics.json``.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import yaml

from .scenario import REPO_ROOT, SCENARIO_DIR, ScenarioError, scenario_roots

SETS_DIR = SCENARIO_DIR / "sets"
DEFAULT_RESULTS = REPO_ROOT / "results"


# ---------------------------------------------------------------------------------------------- scenario sets


@dataclass(frozen=True)
class SetEntry:
    scenario: str
    overrides: dict[str, Any] | None = None


@dataclass(frozen=True)
class ScenarioSet:
    id: str
    title: str
    entries: tuple[SetEntry, ...]


def load_set(ref: str | Path, root: Path | None = None) -> ScenarioSet:
    """A set by name (``scenarios/sets/<name>.yaml``, then ``<private root>/sets/`` for each ``$MDB_PRIVATE_SCENARIOS``
    root) or by file path."""
    roots = [root] if root else [r / "sets" for r, _pack in scenario_roots()]
    p = Path(ref)
    if not (p.suffix in (".yaml", ".yml") and p.is_file()):
        found = next((r / f"{ref}.yaml" for r in roots if (r / f"{ref}.yaml").is_file()), None)
        if found is None:
            known = sorted({x.stem for r in roots if r.is_dir() for x in r.glob("*.yaml")})
            raise ScenarioError(
                f"scenario set '{ref}' not found under {', '.join(str(r) for r in roots)}; "
                f"known sets: {', '.join(known) or 'none'}"
            )
        p = found
    data = yaml.safe_load(p.read_text())
    if not isinstance(data, dict) or not isinstance(data.get("scenarios"), list) or not data["scenarios"]:
        raise ScenarioError(f"{p}: expected a mapping with a non-empty 'scenarios' list")
    entries = []
    for i, e in enumerate(data["scenarios"]):
        if isinstance(e, str):
            entries.append(SetEntry(e))
        elif (
            isinstance(e, dict) and isinstance(e.get("scenario"), str) and set(e) <= {"scenario", "overrides"}
        ):
            entries.append(SetEntry(e["scenario"], e.get("overrides")))
        else:
            raise ScenarioError(f"{p}: scenarios[{i}] must be a scenario id or {{scenario, overrides?}}")
    return ScenarioSet(str(data.get("id", p.stem)), str(data.get("title", "")), tuple(entries))


def parse_seeds(spec: str | int) -> list[int]:
    """``5`` -> seeds 0..4; ``0,1,7`` -> exactly those."""
    s = str(spec).strip()
    if "," in s:
        return [int(x) for x in s.split(",") if x.strip() != ""]
    n = int(s)
    if n < 1:
        raise ValueError("--seeds needs at least 1")
    return list(range(n))


# ---------------------------------------------------------------------------------------------- operator client


class OperatorError(RuntimeError):
    pass


class OperatorClient:
    """The operator API over HTTP (blocking; call from threads)."""

    def __init__(self, url: str, token: str):
        self.url = url.rstrip("/")
        self.http = httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=300)
        self.token = token

    def req(self, method: str, path: str, **kw: Any) -> Any:
        try:
            r = self.http.request(method, f"{self.url}{path}", **kw)
        except httpx.HTTPError as e:
            raise OperatorError(f"operator API at {self.url}: {e}") from e
        if r.status_code >= 400:
            try:
                e = r.json()["error"]
                raise OperatorError(f"{e.get('code')}: {e.get('msg')}")
            except (ValueError, KeyError):
                raise OperatorError(f"HTTP {r.status_code}: {r.text[:300]}") from None
        return r.json()

    def create(
        self, scenario: str, seed: int, overrides: dict[str, Any] | None, info: dict[str, Any]
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"scenario": scenario, "seed": seed, "info": info}
        if overrides:
            body["overrides"] = overrides
        return self.req("POST", "/episodes", json=body)

    def get(self, episode_id: str) -> dict[str, Any]:
        return self.req("GET", f"/episodes/{episode_id}")

    def abort(self, episode_id: str) -> dict[str, Any]:
        return self.req("POST", f"/episodes/{episode_id}/abort")


# ---------------------------------------------------------------------------------------------- one episode


def git_revision() -> str | None:
    try:
        r = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def harness_record(model_cfg: dict[str, Any]) -> dict[str, Any]:
    """Everything that defines a reference-harness row, recorded with every result."""
    from harness import HARNESS_NAME, HARNESS_VERSION
    from harness.context import ARGS_CAP, FULL_TURNS
    from harness.prompt import PROMPT_VERSION, SYSTEM_PROMPT_SHA256

    return {
        "name": HARNESS_NAME,
        "version": HARNESS_VERSION,
        "system_prompt_sha256": SYSTEM_PROMPT_SHA256,
        "system_prompt_version": PROMPT_VERSION,
        "context_policy": {
            "full_turns": FULL_TURNS,
            "older_turns": "own tool calls only",
            "args_cap_chars": ARGS_CAP,
        },
        "tools": "MCP tools of the slot only; no provider web or code tools",
        "model": {k: v for k, v in model_cfg.items() if k not in ("api_key_env",)},
    }


async def run_episode(
    op: OperatorClient,
    entry: SetEntry,
    seed: int,
    model_cfg: dict[str, Any],
    info: dict[str, Any],
    *,
    operator_url: str,
    provider_factory: Any | None = None,
) -> dict[str, Any]:
    """Create one episode, play it with the reference harness, make sure it is scored. Returns the bundle row."""
    from harness.agent import TokenReporter, play
    from harness.providers import make_provider

    created = await asyncio.to_thread(op.create, entry.scenario, seed, entry.overrides, info)
    eid, slot = created["id"], created["slots"][0]
    run_dir = Path(created["run_dir"])
    cap = 16384
    if (
        run_dir / "episode.json"
    ).is_file():  # local service: the scenario's per-turn output cap (timing.max_output_tokens_per_turn)
        cap = int(
            json.loads((run_dir / "episode.json").read_text())["scenario"]["timing"][
                "max_output_tokens_per_turn"
            ]
        )
    provider = provider_factory() if provider_factory else make_provider(model_cfg)
    reporter = TokenReporter(operator_url, op.token, eid)
    hres = None
    err: str | None = None
    try:
        hres = await play(
            slot["mcp_url"],
            slot["token"],
            provider,
            max_output_tokens=cap,
            reporter=reporter,
            log_path=run_dir / "harness.jsonl",
        )
    except Exception as e:  # noqa: BLE001 - a harness crash must still leave a scored, flagged episode
        err = f"{type(e).__name__}: {e}"
    final = await asyncio.to_thread(op.get, eid)
    if final.get("phase") not in ("finished", "recycled"):
        await asyncio.to_thread(op.abort, eid)
        final = await asyncio.to_thread(op.get, eid)
    result = final.get("result") or {}
    row: dict[str, Any] = {
        "scenario": entry.scenario,
        "pack": (final.get("scenario_pack") or "dev"),
        "seed": seed,
        "episode": eid,
        "run_dir": str(run_dir),
        "finish_reason": result.get("finish_reason") or final.get("finish_reason"),
        "passed": result.get("passed"),
        "tool_calls_to_pass": result.get("tool_calls_to_pass"),
        "turns_to_pass": result.get("turns_to_pass"),
        "ticks_to_pass": result.get("ticks_to_pass"),
        "milestones": result.get("milestones"),
        "score": result.get("score"),
        "outcome": result.get("outcome"),
        "efficiency": result.get("efficiency"),
        "harness": {
            "stop": hres.stop if hres else "crashed",
            "error": err or (hres.error if hres else None),
            "model_calls": hres.model_calls if hres else 0,
            "provider_retries": hres.retries if hres else 0,
        },
    }
    if row["harness"]["stop"] in ("provider_error", "crashed"):
        row["harness_error"] = row["harness"][
            "stop"
        ]  # infrastructure failure: leaderboard excludes it by default
    return row


# ---------------------------------------------------------------------------------------------- bundle


def bundle_name(set_id: str, model: str, harness: str) -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return re.sub(r"[^A-Za-z0-9._-]+", "-", f"{set_id}_{model}_{harness}_{stamp}")


def write_bundle_row(bundle: Path, row: dict[str, Any]) -> None:
    with open(bundle / "episodes.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, separators=(",", ":")) + "\n")
    d = bundle / "episodes" / row["episode"]
    d.mkdir(parents=True, exist_ok=True)
    run = Path(row["run_dir"])
    if (run / "metrics.json").is_file():
        shutil.copy2(run / "metrics.json", d / "metrics.json")
    link = d / "run"
    if not link.exists() and run.is_dir():
        link.symlink_to(os.path.relpath(run, d))


async def run_bundle(
    op: OperatorClient,
    operator_url: str,
    sset: ScenarioSet,
    model_id: str,
    model_cfg: dict[str, Any],
    seeds: list[int],
    *,
    results_dir: Path,
    concurrency: int = 1,
    name: str | None = None,
    provider_factory: Any | None = None,
    log: Any = print,
) -> Path:
    harness = harness_record(model_cfg)
    name = name or bundle_name(sset.id, model_id, harness["name"])
    bundle = results_dir / name
    bundle.mkdir(parents=True, exist_ok=False)
    meta = {
        "bundle": name,
        "created_at": time.time(),
        "lane": "verified",  # operator-run reference harness (hand-run episodes are imported as "self_reported")
        "scenario_set": sset.id,
        "scenarios": [e.scenario for e in sset.entries],
        "model": model_id,
        "harness": harness,
        "seeds": seeds,
        "concurrency": concurrency,
        "mdb_revision": git_revision(),
    }
    (bundle / "bundle.json").write_text(json.dumps(meta, indent=1))
    info = {
        "model": model_id,
        "harness": harness["name"],
        "harness_version": harness["version"],
        "harness_config": harness,  # fixed model/reasoning settings and prompt hash travel with every episode
        "bundle": name,
    }
    jobs = [(e, s) for e in sset.entries for s in seeds]
    sem = asyncio.Semaphore(max(1, concurrency))
    rows: list[dict[str, Any]] = []

    async def one(entry: SetEntry, seed: int) -> None:
        async with sem:
            try:
                row = await run_episode(
                    op,
                    entry,
                    seed,
                    model_cfg,
                    info,
                    operator_url=operator_url,
                    provider_factory=provider_factory,
                )
            except Exception as e:  # noqa: BLE001 - e.g. the episode could not be created
                row = {
                    "scenario": entry.scenario,
                    "seed": seed,
                    "episode": f"failed-{entry.scenario.replace('/', '-')}-s{seed}",
                    "run_dir": "",
                    "finish_reason": "not_started",
                    "harness_error": "crashed",
                    "harness": {"stop": "crashed", "error": f"{type(e).__name__}: {e}"},
                }
            rows.append(row)
            write_bundle_row(bundle, row)
            sc = row.get("score") or {}
            log(
                f"{row['scenario']} seed {seed}: {'PASSED' if row.get('passed') else 'not passed'} (raw {sc.get('raw')}) "
                f"tool calls to pass {row.get('tool_calls_to_pass')} "
                f"turns {(row.get('efficiency') or {}).get('turns')} out_tokens {(row.get('efficiency') or {}).get('output_tokens')} "
                f"[{row.get('finish_reason')}{' ' + row['harness_error'] if row.get('harness_error') else ''}] -> {row['episode']}"
            )

    await asyncio.gather(*(one(e, s) for e, s in jobs))
    meta["finished_at"] = time.time()
    meta["episodes"] = len(rows)
    (bundle / "bundle.json").write_text(json.dumps(meta, indent=1))
    return bundle


# ---------------------------------------------------------------------------------------------- CLI


def cmd_run(args: Any) -> int:
    from harness.providers import resolve_model

    from .leaderboard import render_markdown, summarize
    from .manager import EpisodeManager
    from .server import Service

    sys.stdout.reconfigure(line_buffering=True)  # type: ignore[union-attr]
    if args.harness != "reference":
        sys.exit(
            "only --harness reference runs here; Systems-track harnesses run through the Inspect runner (docs/harness.md)"
        )
    try:
        sset = load_set(args.scenario_set)
        seeds = parse_seeds(args.seeds)
        model_cfg = resolve_model(args.model, args.models_file)
    except (ScenarioError, KeyError, ValueError) as e:
        sys.exit(str(e.args[0] if isinstance(e, KeyError) else e))
    results = Path(args.results)
    external = args.operator_url or os.environ.get("MDB_OPERATOR_URL")
    svc = None
    if external:
        token = args.operator_token or os.environ.get("MDB_OPERATOR_TOKEN")
        if not token:
            f = Path(args.runs) / ".operator_token"
            token = f.read_text().strip() if f.is_file() else None
        if not token:
            sys.exit("no operator token: pass --operator-token or set MDB_OPERATOR_TOKEN")
        op_url = external
    else:
        from .baselines import _free_port

        mgr = EpisodeManager(args.runs, max_active=max(1, args.concurrency))
        svc = Service(mgr, port=_free_port(), operator_port=_free_port())
        svc.start_in_thread()
        op_url, token = svc.operator_url, svc.op_token
    print(
        f"set {sset.id}: {len(sset.entries)} scenario(s) x {len(seeds)} seed(s) = {len(sset.entries) * len(seeds)} episodes; "
        f"model {args.model} ({model_cfg['provider']}); concurrency {args.concurrency}"
    )
    try:
        op = OperatorClient(op_url, token)
        bundle = asyncio.run(
            run_bundle(
                op,
                op_url,
                sset,
                args.model,
                model_cfg,
                seeds,
                results_dir=results,
                concurrency=args.concurrency,
                name=args.name,
            )
        )
    finally:
        if svc is not None:
            svc.stop()
    summary = summarize([bundle])
    (bundle / "summary.md").write_text(render_markdown(summary))
    print(f"\nbundle {bundle}\n")
    print(render_markdown(summary))
    return 0
