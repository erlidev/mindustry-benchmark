"""``mdb replay <episode>``: re-simulate an episode from its initial state, seed and ``actions.jsonl`` in a fresh worker.

Per turn the replay applies the logged actions at the logged tick (one ``apply_actions`` call with exactly the list the
live service submitted, in order), then advances the same chunks of ticks. It compares the state hash at every keyframe
(``keyframes.jsonl``) and at the end, and recomputes the score from the replayed outcome. Exit status 0 means an exact match.
No tool calls, harness or model are involved: the log alone determines the game (spec: "Timing model", "Audit").
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

from .scenario import parse_scenario
from .scoring import OutcomeTracker, needs_stats, score_episode
from .worker_client import WorkerClient

SERVICE_JVM_ARGS = ("-XX:+UseSerialGC", "-Xmx512m", "-Xss4m")


def _jsonl(p: Path) -> list[dict[str, Any]]:
    if not p.is_file():
        return []
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def resolve_run_dir(ref: str, runs: str | Path) -> Path:
    p = Path(ref)
    if (p / "episode.json").is_file():
        return p
    q = Path(runs) / ref
    if (q / "episode.json").is_file():
        return q
    near = sorted(x.name for x in Path(runs).glob(f"*{ref}*") if (x / "episode.json").is_file())
    raise FileNotFoundError(
        f"no episode '{ref}' under {runs}" + (f"; did you mean {', '.join(near[:3])}?" if near else "")
    )


def replay_episode(
    run_dir: Path,
    *,
    worker: Any | None = None,
    from_initial_save: bool = False,
    jvm_args: tuple[str, ...] = SERVICE_JVM_ARGS,
    log: Any = print,
) -> dict[str, Any]:
    """Replay and verify. Returns a report; ``report['match']`` is True when every check passed."""
    ep = json.loads((run_dir / "episode.json").read_text())
    metrics = (
        json.loads((run_dir / "metrics.json").read_text()) if (run_dir / "metrics.json").is_file() else None
    )
    scenario = parse_scenario(ep["scenario"], str(run_dir / "episode.json"))
    if scenario.mode == "campaign":  # whole-campaign worlds: mdb/campaign_replay.py
        from .campaign_replay import replay_campaign

        return replay_campaign(run_dir, ep, scenario, metrics, jvm_args, log, worker)
    rows = _jsonl(run_dir / "actions.jsonl")
    keyframes = {k["turn"]: k for k in _jsonl(run_dir / "keyframes.jsonl")}
    checks: list[dict[str, Any]] = []
    t0 = time.time()

    def check(name: str, expected: Any, got: Any, **kw: Any) -> None:
        ok = expected == got
        checks.append({"check": name, "ok": ok, "expected": expected, "got": got, **kw})
        if not ok:
            log(f"  MISMATCH {name}: expected {expected!r}, replay {got!r} {kw or ''}")

    own = worker is None
    w = worker or WorkerClient(run_dir / "replay-data", jvm_args=jvm_args)
    outcome: dict[str, Any] = {}
    try:
        w.start()
        # the same calls, in the same order, as Episode.start
        slots = ep["slots"]
        load = w.load(
            scenario.map_file or scenario.map,
            scenario.mode,
            scenario.rules or None,
            ep["seed"],
            scenario.team_rules or None,
        )
        if from_initial_save:  # restore wipes the world's players, so they are added afterwards
            snap = {
                "save": (run_dir / "initial.msav").read_bytes(),
                "extras": json.loads((run_dir / "initial.extras.json").read_text()),
            }
            w.restore(snap)
        for s in slots:
            w.call("add_player", {"slot": s["index"], "team": s["team"], "name": f"agent{s['index']}"})
        w.call("map_info")
        if not from_initial_save:
            w.snapshot()
        h0 = (w.state_hash() or {}).get("state_hash")
        if ep.get("initial_state_hash"):
            check("initial_state_hash", ep["initial_state_hash"], h0)
        else:
            log("  (no initial_state_hash in episode.json: older log, initial state not checked)")
        check("initial_tick", 0, int(load.get("tick", 0)))
        tracker = OutcomeTracker()
        tick = int(load.get("tick", 0))
        for row in rows:
            slot = row["slot"]
            check(f"turn {row['turn']} apply_tick", row.get("apply_tick", row["tick"]), tick)
            actions = row.get("submitted") or row.get("actions") or []
            if actions:
                payload = [{k: v for k, v in a.items() if k not in ("id", "tool")} for a in actions]
                w.call("apply_actions", {"slot": slot, "actions": payload})
            steps = row.get("steps") or ([row["advanced"]] if row.get("advanced") else [])
            ran = 0
            for n in steps:
                r = w.step(int(n))
                ran += r["ticks"]
                tick = int(r["tick"]) if "tick" in r else tick + r["ticks"]
                tracker.absorb(r.get("events", []))
            check(f"turn {row['turn']} tick_after", row["tick_after"], tick)
            kf = keyframes.get(row["turn"])
            if kf:
                w.snapshot()  # the live service snapshotted here before hashing
                h = (w.state_hash() or {}).get("state_hash")
                check(f"keyframe turn {kf['turn']} state_hash", kf["state_hash"], h, tick=kf["tick"])
        # final outcome, as Episode._finish computes it
        digest = w.call("digest", {"slot": slots[0]["index"] if slots else 0, "waves": 0})
        cores = digest.get("cores") or []
        core_hp = min((c["hp"] for c in cores), default=0.0)
        obs = w.observe()
        stats = w.call("score_stats") if needs_stats(scenario) else None
        outcome = tracker.outcome(
            scenario,
            wave=int(obs.get("wave", 1)),
            core_hp=core_hp,
            tick=int(obs.get("tick", tick)),
            stats=stats,
        )
        outcome["final_state_hash"] = obs.get("state_hash")
        score = score_episode(scenario, outcome)
        if metrics is not None:
            mo = metrics.get("outcome") or {}
            for k in (
                "wave",
                "won",
                "lost",
                "buildings_lost",
                "lost_value",
                "built_value",
                "enemy",
                "production",
                "tick",
                "final_state_hash",
            ):
                if k in mo:
                    check(f"final {k}", mo[k], outcome[k])
            check("final core_hp", round(mo.get("core_hp", 0.0), 3), round(core_hp, 3))
            for k in ("raw", "normalized", "tie_breaks", "superhuman_margin"):
                check(f"score.{k}", metrics["score"].get(k), score.get(k))
    finally:
        if own:
            w.close()
    report = {
        "episode": ep["id"],
        "match": all(c["ok"] for c in checks),
        "checks": len(checks),
        "failed": [c for c in checks if not c["ok"]],
        "keyframes_checked": sum(1 for c in checks if c["check"].startswith("keyframe")),
        "turns": len(rows),
        "from_initial_save": from_initial_save,
        "replayed_outcome": outcome,
        "replay_seconds": round(time.time() - t0, 1),
    }
    return report


def cmd_replay(args: Any) -> int:
    try:
        run_dir = resolve_run_dir(args.episode, args.runs)
    except FileNotFoundError as e:
        sys.exit(str(e))
    print(
        f"replaying {run_dir.name}"
        + (" from initial.msav" if args.from_initial_save else " from the scenario and seed")
    )
    report = replay_episode(run_dir, from_initial_save=args.from_initial_save)
    (run_dir / "replay.json").write_text(json.dumps(report, indent=1, default=str))
    out = report["replayed_outcome"]
    print(
        f"{'EXACT MATCH' if report['match'] else 'MISMATCH'}: {report['turns']} turns, {report['keyframes_checked']} keyframe hashes, "
        f"final hash {str(out.get('final_state_hash'))[:16]}..., wave {out.get('wave')}, "
        f"{report['checks'] - len(report['failed'])}/{report['checks']} checks passed, {report['replay_seconds']} s"
    )
    return 0 if report["match"] else 1


# ---------------------------------------------------------------------------------------------- audit


def sample_rows(
    rows: list[dict[str, Any]], fraction: float, seed: int = 0, *, minimum: int = 1
) -> list[dict[str, Any]]:
    """A reproducible random sample of a bundle's scored episodes (spec "Audit": the operator re-simulates a random 10%).
    Rows lost to infrastructure failures (no score) are not audited; at least ``minimum`` episode is, when any exist."""
    import math
    import random

    eligible = [r for r in rows if r.get("score") and r.get("run_dir") and not r.get("harness_error")]
    if not eligible:
        return []
    n = min(len(eligible), max(minimum, math.ceil(len(eligible) * fraction)))
    picked = random.Random(seed).sample(range(len(eligible)), n)
    return [eligible[i] for i in sorted(picked)]


def cmd_audit(args: Any) -> int:
    """``mdb audit <bundle...>``: replay a random fraction of each bundle's episodes and reject scores that do not reproduce."""
    from .leaderboard import load_bundle

    if not 0 < args.fraction <= 1:
        sys.exit("--fraction must be in (0, 1]")
    failed = checked = 0
    for bpath in args.bundles:
        b = load_bundle(bpath)
        picked = sample_rows(b["rows"], args.fraction, args.seed)
        print(
            f"{b['meta'].get('bundle', bpath)}: auditing {len(picked)} of {len(b['rows'])} episodes (seed {args.seed})"
        )
        results = []
        for row in picked:
            run_dir = Path(row["run_dir"])
            try:
                report = replay_episode(run_dir)
                ok, detail = (
                    report["match"],
                    f"{report['checks'] - len(report['failed'])}/{report['checks']} checks",
                )
            except Exception as e:  # noqa: BLE001 - an unreplayable episode is an audit failure, not a crash
                ok, detail = False, f"{type(e).__name__}: {e}"
            checked += 1
            failed += not ok
            results.append(
                {"episode": row["episode"], "scenario": row["scenario"], "match": ok, "detail": detail}
            )
            print(f"  {row['episode']}: {'EXACT MATCH' if ok else 'MISMATCH'} ({detail})")
        (Path(bpath) / "audit.json").write_text(
            json.dumps(
                {
                    "fraction": args.fraction,
                    "seed": args.seed,
                    "episodes": len(b["rows"]),
                    "audited": results,
                },
                indent=1,
            )
        )
    print(
        f"audit: {checked - failed}/{checked} reproduced"
        + ("" if not failed else "; REJECT the mismatching scores")
    )
    return 0 if not failed else 1
