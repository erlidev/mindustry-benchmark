"""``mdb leaderboard``: aggregate results bundles per scenario and model(+harness) with 95% bootstrap CIs over seeds.

Headline number: mean normalized score (0-1, clamped). Next to it: the *superhuman margin* (mean unclamped excess above the
reference bot, so a model that beats the reference is visible even though the score saturates at 1), and the efficiency
metrics (reported, never folded into the score).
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
    groups: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for b in map(load_bundle, bundles):
        meta = b["meta"]
        model = meta["model"]
        h = meta.get("harness") or {}
        label = f"{h.get('name', '?')} {h.get('version', '')}".strip()
        reasoning = (
            json.dumps((h.get("model") or {}).get("reasoning"), sort_keys=True)
            if (h.get("model") or {}).get("reasoning")
            else ""
        )
        for row in b["rows"]:
            g = groups.setdefault(
                (row["scenario"], model, label, reasoning),
                {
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
    for (_sc, _m, _h, _r), g in sorted(groups.items()):
        rows = g["rows"]
        norm = [r["score"]["normalized"] for r in rows if r["score"].get("normalized") is not None]
        raw = [r["score"]["raw"] for r in rows]
        unc = [u for u in (unclamped(r["score"]) for r in rows) if u is not None]
        margin = [max(0.0, u - 1.0) for u in unc]
        entry: dict[str, Any] = {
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
        }
        for key, _label in EFFICIENCY:
            vals = [
                r["efficiency"][key]
                for r in rows
                if r.get("efficiency") and r["efficiency"].get(key) is not None
            ]
            entry[key] = _mean(vals)
        out_rows.append(entry)
    # overall per model+harness: mean of scenario means (each scenario counts once)
    by_model: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for e in out_rows:
        by_model[(e["model"], e["harness"], e["reasoning"])].append(e)
    overall = []
    for (m, h, rs), es in sorted(by_model.items()):
        sc = [e["score_mean"] for e in es if e["score_mean"] is not None]
        mg = [e["superhuman_margin"] for e in es if e["superhuman_margin"] is not None]
        overall.append(
            {
                "model": m,
                "harness": h,
                "reasoning": rs,
                "scenarios": len(es),
                "episodes": sum(e["n"] for e in es),
                "score_mean": _mean(sc),
                "superhuman_margin": _mean(mg),
            }
        )
    overall.sort(key=lambda o: -(o["score_mean"] if o["score_mean"] is not None else -1))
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


def render_markdown(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    if len(summary["overall"]) > 0:
        lines += [
            "## Overall",
            "",
            "| Model | Harness | Scenarios | Episodes | Score (mean of scenarios) | Superhuman margin |",
            "| --- | --- | ---: | ---: | ---: | ---: |",
        ]
        for o in summary["overall"]:
            lines.append(
                f"| {_model_label(o)} | {o['harness']} | {o['scenarios']} | {o['episodes']} | {_f(o['score_mean'])} | {_f(o['superhuman_margin'])} |"
            )
        lines.append("")
    lines += [
        "## Per scenario",
        "",
        "Score = mean normalized 0-1 with 95% bootstrap CI over seeds. Superhuman margin = mean unclamped excess above the reference bot.",
        "",
        "| Scenario | Model | Harness | n | Score | 95% CI | Raw | Superhuman margin | "
        + " | ".join(label for _k, label in EFFICIENCY)
        + " |",
        "| --- | --- | --- | ---: | ---: | --- | ---: | ---: | "
        + " | ".join("---:" for _ in EFFICIENCY)
        + " |",
    ]
    for e in summary["rows"]:
        ci = e["score_ci95"]
        ci_s = f"[{ci[0]:.3f}, {ci[1]:.3f}]" if ci else "-"
        note = (
            f" (+{e['excluded_infra_failures']} infra failures excluded)"
            if e["excluded_infra_failures"]
            else ""
        )
        lines.append(
            f"| {e['scenario']} | {_model_label(e)} | {e['harness']} | {e['n']}{note} | {_f(e['score_mean'])} | {ci_s} | {_f(e['raw_mean'], 2)} | "
            f"{_f(e['superhuman_margin'])} | " + " | ".join(_g(e[k]) for k, _l in EFFICIENCY) + " |"
        )
    lines.append("")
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
