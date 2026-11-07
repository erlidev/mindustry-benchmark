"""``mdb import-runs``: turn hand-run episode directories into results bundles the leaderboard can read.

Hand-run episodes (``mdb episode create --model/--harness/--harness-version/--web``, ``mdb play``) record their declared setup in
``episode.json``. They become **self-reported** bundles (one per declared model + harness + version + web setting); the
leaderboard prints them in their own lane. Episodes the operator ran through the Inspect runner (``runner: inspect`` in
``episode.json``) become **verified** bundles. Anything else has no declared setup and is refused, because a row without a
model/harness/web label cannot be placed on the leaderboard (spec "Fairness", "Reporting rules").
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from .run import git_revision, write_bundle_row


class ImportRunsError(Exception):
    pass


def _episode_setup(run: Path, over: dict[str, str]) -> tuple[str, dict[str, Any]]:
    """(lane, setup) of one run directory. ``setup``: model, harness, harness_version, web."""
    ep_file, metrics_file = run / "episode.json", run / "metrics.json"
    if not ep_file.is_file() or not metrics_file.is_file():
        raise ImportRunsError(f"{run}: needs episode.json and metrics.json (is the episode finished?)")
    ep = json.loads(ep_file.read_text())
    metrics = json.loads(metrics_file.read_text())
    declared = dict(ep.get("declared") or metrics.get("declared") or {})
    declared.update({k: v for k, v in over.items() if v})
    if ep.get("runner") == "inspect" and not ep.get("declared"):
        return "verified", {
            "model": str(ep.get("model") or "unknown"),
            "harness": str(ep.get("harness") or "inspect"),
            "harness_version": str(ep.get("harness_version") or ""),
            "web": "sandboxed",
        }
    if not any(declared.get(k) for k in ("model", "harness")):
        raise ImportRunsError(
            f"{run}: no declared setup. Create episodes with `mdb episode create --model M --harness H "
            "--harness-version V --web off|on`, or pass those flags to import-runs"
        )
    return "self_reported", {
        "model": str(declared.get("model") or "unknown"),
        "harness": str(declared.get("harness") or "unknown"),
        "harness_version": str(declared.get("harness_version") or ""),
        "web": str(declared.get("web") or "undeclared"),
    }


def _row(run: Path, ep: dict[str, Any], m: dict[str, Any]) -> dict[str, Any]:
    return {
        "scenario": m["scenario"],
        "pack": m.get("pack", "dev"),
        "seed": m["seed"],
        "episode": m["episode"],
        "run_dir": str(run.resolve()),
        "finish_reason": m.get("finish_reason"),
        "passed": m.get("passed"),
        "tool_calls_to_pass": m.get("tool_calls_to_pass"),
        "turns_to_pass": m.get("turns_to_pass"),
        "ticks_to_pass": m.get("ticks_to_pass"),
        "milestones": m.get("milestones"),
        "score": m.get("score"),
        "outcome": m.get("outcome"),
        "efficiency": m.get("efficiency"),
        "harness": {"stop": "imported"},
    }


def import_runs(
    run_dirs: list[Path], results_dir: Path, *, name: str | None = None, over: dict[str, str] | None = None
) -> list[Path]:
    """Write one bundle per (lane, setup) found in ``run_dirs``. Returns the bundle directories."""
    groups: dict[tuple[str, tuple[tuple[str, Any], ...]], list[Path]] = {}
    for run in run_dirs:
        lane, setup = _episode_setup(run, over or {})
        groups.setdefault((lane, tuple(sorted(setup.items()))), []).append(run)
    out: list[Path] = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for i, ((lane, setup_items), runs) in enumerate(sorted(groups.items())):
        setup = dict(setup_items)
        base = name or f"{lane}_{setup['model']}_{setup['harness']}_{stamp}"
        if name and len(groups) > 1:
            base = f"{name}-{i + 1}"
        bundle = results_dir / re.sub(r"[^A-Za-z0-9._-]+", "-", base)
        bundle.mkdir(parents=True, exist_ok=False)
        eps = [
            (r, json.loads((r / "episode.json").read_text()), json.loads((r / "metrics.json").read_text()))
            for r in runs
        ]
        meta: dict[str, Any] = {
            "bundle": bundle.name,
            "created_at": time.time(),
            "lane": lane,
            "imported": True,
            "scenario_set": None,
            "scenarios": sorted({m["scenario"] for _r, _e, m in eps}),
            "model": setup["model"],
            "harness": {"name": setup["harness"], "version": setup["harness_version"]},
            "seeds": sorted({m["seed"] for _r, _e, m in eps}),
            "mdb_revision": git_revision(),
            "episodes": len(eps),
        }
        if lane == "self_reported":
            meta["declared"] = {"web": setup["web"], "note": "as declared by the submitter; not verified"}
        (bundle / "bundle.json").write_text(json.dumps(meta, indent=1))
        for r, e, m in eps:
            write_bundle_row(bundle, _row(r, e, m))
        out.append(bundle)
    return out


def cmd_import_runs(args: Any) -> int:
    from .leaderboard import render_markdown, summarize

    try:
        bundles = import_runs(
            [Path(p) for p in args.runs],
            Path(args.results),
            name=args.name,
            over={
                "model": args.model,
                "harness": args.harness,
                "harness_version": args.harness_version,
                "web": args.web,
            },
        )
    except ImportRunsError as e:
        print(f"error: {e}")
        return 2
    for b in bundles:
        meta = json.loads((b / "bundle.json").read_text())
        (b / "summary.md").write_text(render_markdown(summarize([b])))
        print(
            f"wrote {b} ({meta['lane']}, {meta['episodes']} episodes: {meta['model']} / {meta['harness']['name']})"
        )
    return 0
