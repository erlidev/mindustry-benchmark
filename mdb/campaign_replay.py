"""``mdb replay`` for campaign episodes: restore the starting data directory (``campaign-start/``) into a fresh worker JVM,
re-run ``campaign_start``, then replay ``actions.jsonl`` (queued actions and waits) interleaved with ``campaign.jsonl``
(research and launch calls, each at the turn boundary where it happened). Compares keyframe state hashes, the final state
hash, the campaign score inputs (captured sectors, researched nodes) and the score.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .campaign import copy_checkpoint, required_nodes, score_campaign
from .scenario import Scenario
from .worker_client import WorkerClient


def _jsonl(p: Path) -> list[dict[str, Any]]:
    if not p.is_file():
        return []
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def replay_campaign(
    run_dir: Path,
    ep: dict[str, Any],
    scenario: Scenario,
    metrics: dict[str, Any] | None,
    jvm_args: tuple[str, ...],
    log: Any = print,
    worker: Any | None = None,
) -> dict[str, Any]:
    rows = _jsonl(run_dir / "actions.jsonl")
    ops = _jsonl(run_dir / "campaign.jsonl")
    keyframes = {k["turn"]: k for k in _jsonl(run_dir / "keyframes.jsonl")}
    by_turn: dict[int, list[dict[str, Any]]] = {}
    for o in ops:
        by_turn.setdefault(int(o["after_turn"]), []).append(o)
    checks: list[dict[str, Any]] = []
    t0 = time.time()

    def check(name: str, expected: Any, got: Any, **kw: Any) -> None:
        ok = expected == got
        checks.append({"check": name, "ok": ok, "expected": expected, "got": got, **kw})
        if not ok:
            log(f"  MISMATCH {name}: expected {expected!r}, replay {got!r} {kw or ''}")

    own = worker is None
    data = run_dir / "replay-data"
    start = run_dir / "campaign-start"
    copy_checkpoint(start if start.is_dir() else None, data)
    w = worker or WorkerClient(data, jvm_args=jvm_args, campaign=True)
    outcome: dict[str, Any] = {}
    score: dict[str, Any] = {}
    try:
        w.start()
        slots = ep["slots"]
        load = w.call("campaign_start", {"seed": ep["seed"]})
        for s in slots:
            w.call("add_player", {"slot": s["index"], "team": s["team"], "name": f"agent{s['index']}"})
        w.call("map_info")
        w.snapshot()
        h0 = (w.state_hash() or {}).get("state_hash")
        if ep.get("initial_state_hash"):
            check("initial_state_hash", ep["initial_state_hash"], h0)
        tick = int(load.get("tick", 0))

        def run_ops(after_turn: int) -> None:
            nonlocal tick
            for o in by_turn.get(after_turn, []):
                r = w.call(o["op"], o["args"])
                if o["op"] == "launch":
                    tick = int(r.get("tick", tick))
                    check(f"op {o['seq']} launch sector", o["result"].get("sector"), r.get("sector"))
                elif o["op"] == "mine":
                    check(f"op {o['seq']} mine", o["result"].get("mining"), r.get("mining"))
                elif o["op"] == "research":
                    check(f"op {o['seq']} research unlocked", o["result"].get("unlocked"), r.get("unlocked"))
                    check(f"op {o['seq']} research spent", o["result"].get("spent"), r.get("spent"))

        for row in rows:
            slot = row["slot"]
            run_ops(row["turn"] - 1)
            check(f"turn {row['turn']} apply_tick", row.get("apply_tick", row["tick"]), tick)
            actions = row.get("submitted") or row.get("actions") or []
            if actions:
                payload = [{k: v for k, v in a.items() if k not in ("id", "tool")} for a in actions]
                w.call("apply_actions", {"slot": slot, "actions": payload})
            steps = row.get("steps") or ([row["advanced"]] if row.get("advanced") else [])
            for n in steps:
                r = w.step(int(n))
                tick = int(r["tick"]) if "tick" in r else tick + r["ticks"]
            check(f"turn {row['turn']} tick_after", row["tick_after"], tick)
            kf = keyframes.get(row["turn"])
            if kf:
                w.snapshot()
                h = (w.state_hash() or {}).get("state_hash")
                check(f"keyframe turn {kf['turn']} state_hash", kf["state_hash"], h, tick=kf["tick"])
        run_ops(len(rows))
        # final state, as CampaignEpisode._finish computes it
        digest = w.call("digest", {"slot": slots[0]["index"] if slots else 0, "waves": 0})
        cores = digest.get("cores") or []
        core_hp = min((c["hp"] for c in cores), default=0.0)
        w.call("campaign_flush")
        nodes = required_nodes(scenario.campaign)
        cs = w.call("campaign_score", {"nodes": nodes} if nodes else {})
        obs = w.observe()
        outcome = {
            "tick": int(obs.get("tick", tick)),
            "final_state_hash": obs.get("state_hash"),
            "core_hp": core_hp,
            "campaign": cs,
        }
        score = score_campaign(scenario, cs, tick)
        if metrics is not None:
            mo = metrics.get("outcome") or {}
            check("final tick", mo.get("tick"), outcome["tick"])
            check("final state hash", mo.get("final_state_hash"), outcome["final_state_hash"])
            check("final campaign", mo.get("campaign"), cs)
            for k in ("raw", "normalized", "tie_breaks", "components"):
                check(f"score.{k}", metrics["score"].get(k), score.get(k))
    finally:
        if own:
            w.close()
    return {
        "episode": ep["id"],
        "match": all(c["ok"] for c in checks),
        "checks": len(checks),
        "failed": [c for c in checks if not c["ok"]],
        "keyframes_checked": sum(1 for c in checks if c["check"].startswith("keyframe")),
        "turns": len(rows),
        "campaign_ops": len(ops),
        "from_initial_save": False,
        "replayed_outcome": outcome,
        "replay_seconds": round(time.time() - t0, 1),
    }
