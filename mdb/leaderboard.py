"""``mdb leaderboard``: aggregate results bundles per scenario and model(+harness) with 95% bootstrap CIs over seeds.

Headline number: mean normalized score (0-1, clamped). Next to it: the *superhuman margin* (mean unclamped excess above the
reference bot, so a model that beats the reference is visible even though the score saturates at 1), and the efficiency
metrics (reported, never folded into the score).

Lanes (spec "Fairness"/"Reporting rules"): ``verified`` rows come from bundles the operator ran (``mdb run``, the Inspect
runner); ``self_reported`` rows come from hand-run episodes imported with ``mdb import-runs`` and carry the harness' own
declared model, harness, version and web setting. The lanes are ranked and printed separately and never averaged together.
Each row also reports how much the agent relied on the game-reference tools (lookup, read_manual, search_reference, ...).
"""

from __future__ import annotations

import json
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

BOOTSTRAP_RESAMPLES = 10_000
BOOTSTRAP_SEED = 20260101  # fixed, so the same bundles always print the same intervals

# efficiency fields shown/aggregated: (json key, label)
EFFICIENCY = [
    ("turns", "turns"),
    ("tool_calls", "tool calls"),
    ("game_ticks", "ticks"),
    ("output_tokens", "output tokens"),
    ("invalid_action_rate", "invalid rate"),
    ("actions_per_game_minute", "actions/min"),
    ("wall_clock_seconds", "wall s"),
]


def bootstrap_ci(
    values: list[float], *, resamples: int = BOOTSTRAP_RESAMPLES, level: float = 0.95
) -> tuple[float, float]:
    """Percentile bootstrap CI of the mean. One value gives a degenerate interval."""
    n = len(values)
    if n == 0:
        return (float("nan"), float("nan"))
    if n == 1 or len(set(values)) == 1:
        return (values[0], values[0])
    rng = random.Random(BOOTSTRAP_SEED)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(resamples))
    lo = means[int((1 - level) / 2 * resamples)]
    hi = means[min(resamples - 1, int((1 + level) / 2 * resamples))]
    return (lo, hi)


LANES = ("verified", "self_reported")


def bundle_lane(meta: dict[str, Any]) -> str:
    """Lane a bundle belongs to. Bundles written before lanes existed are operator runs unless they carry a declaration."""
    lane = meta.get("lane")
    if lane in LANES:
        return str(lane)
    return "self_reported" if meta.get("declared") else "verified"


def episode_reference_usage(row: dict[str, Any]) -> dict[str, Any] | None:
    """Reference-tool calls of one episode: ``{calls, tool_calls, by_tool}``. Read from ``efficiency`` (recorded since the
    usage report was added); older episodes are counted from their ``transcript.jsonl``. None when neither exists."""
    eff = row.get("efficiency") or {}
    if eff.get("reference_calls") is not None:
        return {
            "calls": eff["reference_calls"],
            "tool_calls": eff.get("tool_calls") or 0,
            "by_tool": dict(eff.get("reference_by_tool") or {}),
        }
    t = Path(row.get("run_dir") or "") / "transcript.jsonl"
    if not row.get("run_dir") or not t.is_file():
        return None
    from .reference import TOOL_NAMES

    by_tool: dict[str, int] = {}
    total = 0
    for line in t.read_text(encoding="utf-8").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        name = ev.get("tool")
        if not name:
            continue
        total += 1
        if name in TOOL_NAMES:
            by_tool[name] = by_tool.get(name, 0) + 1
    return {"calls": sum(by_tool.values()), "tool_calls": total, "by_tool": dict(sorted(by_tool.items()))}


def _usage_summary(usages: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Mean reference calls per episode, pooled share of all tool calls, and mean calls per episode by tool."""
    if not usages:
        return None
    n = len(usages)
    calls = sum(u["calls"] for u in usages)
    total = sum(u["tool_calls"] for u in usages)
    by_tool: dict[str, float] = defaultdict(float)
    for u in usages:
        for k, v in u["by_tool"].items():
            by_tool[k] += v / n
    return {
        "calls_per_episode": calls / n,
        "share": calls / total if total else None,
        "by_tool": {k: round(v, 2) for k, v in sorted(by_tool.items(), key=lambda kv: -kv[1])},
        "episodes": n,
    }


def load_bundle(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    meta = json.loads((p / "bundle.json").read_text())
    rows = [json.loads(line) for line in (p / "episodes.jsonl").read_text().splitlines() if line.strip()]
    return {"path": str(p), "meta": meta, "rows": rows}


def unclamped(score: dict[str, Any]) -> float | None:
    """(raw - idle) / (reference - idle), not clamped; None when the scenario has no baselines."""
    idle, ref, raw = score.get("idle_baseline"), score.get("reference"), score.get("raw")
    if idle is None or ref is None or raw is None or ref <= idle:
        return None
    return (raw - idle) / (ref - idle)


def _mean(xs: list[float]) -> float | None:
    return statistics.fmean(xs) if xs else None


def summarize(bundles: list[str | Path], *, include_errors: bool = False) -> dict[str, Any]:
    """Group episode rows by (scenario, model, harness+version) across all given bundles."""
    groups: dict[tuple[str, str, str, str, str, str], dict[str, Any]] = {}
    for b in map(load_bundle, bundles):
        meta = b["meta"]
        model = meta["model"]
        lane = bundle_lane(meta)
        web = str((meta.get("declared") or {}).get("web") or "") if lane == "self_reported" else ""
        h = meta.get("harness") or {}
        label = f"{h.get('name', '?')} {h.get('version', '')}".strip()
        reasoning = (
            json.dumps((h.get("model") or {}).get("reasoning"), sort_keys=True)
            if (h.get("model") or {}).get("reasoning")
            else ""
        )
        for row in b["rows"]:
            g = groups.setdefault(
                (lane, row["scenario"], model, label, reasoning, web),
                {
                    "lane": lane,
                    "web": web,
                    "scenario": row["scenario"],
                    "model": model,
                    "harness": label,
                    "reasoning": reasoning,
                    "rows": [],
                    "excluded": 0,
                    "bundles": set(),
                },
            )
            g["bundles"].add(meta["bundle"])
            if row.get("harness_error") and not include_errors:
                g["excluded"] += 1
                continue
            if not row.get("score"):
                g["excluded"] += 1
                continue
            g["rows"].append(row)
    out_rows = []
    for _key, g in sorted(groups.items(), key=lambda kv: (LANES.index(kv[0][0]), kv[0][1:])):
        rows = g["rows"]
        norm = [r["score"]["normalized"] for r in rows if r["score"].get("normalized") is not None]
        raw = [r["score"]["raw"] for r in rows]
        unc = [u for u in (unclamped(r["score"]) for r in rows) if u is not None]
        margin = [max(0.0, u - 1.0) for u in unc]
        usages = [(r["episode"], episode_reference_usage(r)) for r in rows]
        entry: dict[str, Any] = {
            "lane": g["lane"],
            "web": g["web"],
            "scenario": g["scenario"],
            "model": g["model"],
            "harness": g["harness"],
            "reasoning": g["reasoning"],
            "bundles": sorted(g["bundles"]),
            "seeds": sorted(r["seed"] for r in rows),
            "n": len(rows),
            "excluded_infra_failures": g["excluded"],
            "score_mean": _mean(norm),
            "score_ci95": bootstrap_ci(norm) if norm else None,
            "raw_mean": _mean(raw),
            "superhuman_margin": _mean(margin),
            "unclamped_mean": _mean(unc),
            "wins": sum(1 for r in rows if (r.get("outcome") or {}).get("won")),
            "episodes": [r["episode"] for r in rows],
            "reference_usage": _usage_summary([u for _e, u in usages if u]),
            "per_episode_reference": [
                {
                    "episode": e,
                    "calls": u["calls"],
                    "share": (u["calls"] / u["tool_calls"] if u["tool_calls"] else None),
                    "by_tool": u["by_tool"],
                }
                for e, u in usages
                if u
            ],
        }
        entry["_usages"] = [u for _e, u in usages if u]
        for key, _label in EFFICIENCY:
            vals = [
                r["efficiency"][key]
                for r in rows
                if r.get("efficiency") and r["efficiency"].get(key) is not None
            ]
            entry[key] = _mean(vals)
        out_rows.append(entry)
    # overall per model+harness: mean of scenario means (each scenario counts once)
    by_model: dict[tuple[str, str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for e in out_rows:
        by_model[(e["lane"], e["model"], e["harness"], e["reasoning"], e["web"])].append(e)
    overall = []
    for (lane, m, h, rs, web), es in sorted(
        by_model.items(), key=lambda kv: (LANES.index(kv[0][0]), kv[0][1:])
    ):
        sc = [e["score_mean"] for e in es if e["score_mean"] is not None]
        mg = [e["superhuman_margin"] for e in es if e["superhuman_margin"] is not None]
        overall.append(
            {
                "lane": lane,
                "web": web,
                "model": m,
                "harness": h,
                "reasoning": rs,
                "reference_usage": _usage_summary([u for e in es for u in e["_usages"]]),
                "scenarios": len(es),
                "episodes": sum(e["n"] for e in es),
                "score_mean": _mean(sc),
                "superhuman_margin": _mean(mg),
            }
        )
    overall.sort(
        key=lambda o: (LANES.index(o["lane"]), -(o["score_mean"] if o["score_mean"] is not None else -1))
    )
    for e in out_rows:
        del e["_usages"]
    return {
        "bootstrap": {"resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED, "level": 0.95},
        "overall": overall,
        "rows": out_rows,
    }


def _f(v: float | None, nd: int = 3) -> str:
    return "-" if v is None else f"{v:.{nd}f}"


def _g(v: float | None) -> str:
    """Compact number for efficiency columns."""
    if v is None:
        return "-"
    return f"{v:.0f}" if abs(v) >= 100 else f"{v:.2f}".rstrip("0").rstrip(".")


def _model_label(row: dict[str, Any]) -> str:
    """Models-track rows are model + reasoning setting (spec "Reporting rules")."""
    if not row.get("reasoning"):
        return str(row["model"])

    def flat(v: Any, prefix: str = "") -> list[str]:
        if isinstance(v, dict):
            return [x for k, sub in sorted(v.items()) for x in flat(sub, f"{prefix}{k}.")]
        return [f"{prefix[:-1]}={v}"]

    try:
        parts = flat(json.loads(row["reasoning"]))
    except ValueError:
        parts = [str(row["reasoning"])]
    return f"{row['model']} [{', '.join(parts)}]"


LANE_TITLES = {
    "verified": "Verified (operator-run)",
    "self_reported": "Self-reported (hand-run harness, declared setup; not verified)",
}
LANE_NOTES = {
    "self_reported": (
        "Run by the submitter with their own harness; model, harness, version and web setting are as declared. "
        "These rows join the verified leaderboard only if the operator re-runs them."
    ),
}


def _pct(v: float | None) -> str:
    return "-" if v is None else f"{100 * v:.1f}%"


def _tools(by_tool: dict[str, float]) -> str:
    return ", ".join(f"{k} {_g(v)}" for k, v in by_tool.items()) or "-"


def _lane_markdown(lane: str, overall: list[dict[str, Any]], rows: list[dict[str, Any]]) -> list[str]:
    sr = lane == "self_reported"
    web_h, web_s = (" Web |", " --- |") if sr else ("", "")
    lines = [f"## {LANE_TITLES[lane]}", ""]
    if lane in LANE_NOTES:
        lines += [LANE_NOTES[lane], ""]
    lines += [
        "### Overall",
        "",
        f"| Model | Harness |{web_h} Scenarios | Episodes | Score (mean of scenarios) | Superhuman margin |",
        f"| --- | --- |{web_s} ---: | ---: | ---: | ---: |",
    ]
    for o in overall:
        web = f" {o['web'] or '-'} |" if sr else ""
        lines.append(
            f"| {_model_label(o)} | {o['harness']} |{web} {o['scenarios']} | {o['episodes']} | {_f(o['score_mean'])} | {_f(o['superhuman_margin'])} |"
        )
    lines += [
        "",
        "### Reference-tool usage",
        "",
        "Calls to the game-reference tools (lookup, read_manual, search_reference, ...) per episode and their share of all tool calls.",
        "",
        f"| Model | Harness |{web_h} Episodes | Reference calls / episode | Share of tool calls | By tool (calls / episode) |",
        f"| --- | --- |{web_s} ---: | ---: | ---: | --- |",
    ]
    for o in overall:
        u = o.get("reference_usage")
        web = f" {o['web'] or '-'} |" if sr else ""
        if u:
            lines.append(
                f"| {_model_label(o)} | {o['harness']} |{web} {u['episodes']} | {_g(u['calls_per_episode'])} | {_pct(u['share'])} | {_tools(u['by_tool'])} |"
            )
        else:
            lines.append(f"| {_model_label(o)} | {o['harness']} |{web} 0 | - | - | - |")
    lines += [
        "",
        "### Per scenario",
        "",
        "Score = mean normalized 0-1 with 95% bootstrap CI over seeds. Superhuman margin = mean unclamped excess above the reference bot. "
        "Ref calls = reference-tool calls per episode.",
        "",
        f"| Scenario | Model | Harness |{web_h} n | Score | 95% CI | Raw | Superhuman margin | "
        + " | ".join(label for _k, label in EFFICIENCY)
        + " | ref calls | ref share |",
        f"| --- | --- | --- |{web_s} ---: | ---: | --- | ---: | ---: | "
        + " | ".join("---:" for _ in EFFICIENCY)
        + " | ---: | ---: |",
    ]
    for e in rows:
        ci = e["score_ci95"]
        ci_s = f"[{ci[0]:.3f}, {ci[1]:.3f}]" if ci else "-"
        note = (
            f" (+{e['excluded_infra_failures']} infra failures excluded)"
            if e["excluded_infra_failures"]
            else ""
        )
        u = e.get("reference_usage") or {}
        web = f" {e['web'] or '-'} |" if sr else ""
        lines.append(
            f"| {e['scenario']} | {_model_label(e)} | {e['harness']} |{web} {e['n']}{note} | {_f(e['score_mean'])} | {ci_s} | {_f(e['raw_mean'], 2)} | "
            f"{_f(e['superhuman_margin'])} | "
            + " | ".join(_g(e[k]) for k, _l in EFFICIENCY)
            + f" | {_g(u.get('calls_per_episode'))} | {_pct(u.get('share'))} |"
        )
    lines.append("")
    return lines


def render_markdown(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    for lane in LANES:
        overall = [o for o in summary["overall"] if o["lane"] == lane]
        rows = [r for r in summary["rows"] if r["lane"] == lane]
        if overall or rows:
            lines += _lane_markdown(lane, overall, rows)
    b = summary["bootstrap"]
    lines.append(
        f"CI: percentile bootstrap of the mean, {b['resamples']} resamples, seed {b['seed']}. Fewer than 5 seeds is a smoke run, not a result."
    )
    return "\n".join(lines) + "\n"


def cmd_leaderboard(args: Any) -> int:
    summary = summarize(args.bundles, include_errors=args.include_errors)
    md = render_markdown(summary)
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "leaderboard.md").write_text(md)
        (out / "leaderboard.json").write_text(json.dumps(summary, indent=1))
        print(f"wrote {out}/leaderboard.md and leaderboard.json")
    if args.format == "json":
        print(json.dumps(summary, indent=1))
    else:
        print(md)
    return 0
