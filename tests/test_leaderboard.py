"""Leaderboard aggregation: means, bootstrap CIs, superhuman margin, error exclusion, scenario-set loading."""

from __future__ import annotations

import json

import pytest

from mdb.leaderboard import bootstrap_ci, render_markdown, summarize
from mdb.run import load_set, parse_seeds
from mdb.scenario import ScenarioError, list_scenarios


def mk_bundle(tmp_path, name, model, raws, *, reference=15, idle=1, errors=0):
    b = tmp_path / name
    b.mkdir()
    (b / "bundle.json").write_text(
        json.dumps(
            {
                "bundle": name,
                "model": model,
                "harness": {
                    "name": "reference",
                    "version": "1",
                    "model": {"reasoning": {"effort": "medium"}},
                },
            }
        )
    )
    rows = []
    for seed, raw in enumerate(raws):
        unc = (raw - idle) / (reference - idle)
        rows.append(
            {
                "scenario": "survival/ground-zero-15",
                "seed": seed,
                "episode": f"{name}-{seed}",
                "run_dir": "",
                "score": {
                    "raw": raw,
                    "idle_baseline": idle,
                    "reference": reference,
                    "normalized": max(0.0, min(1.0, unc)),
                },
                "outcome": {"won": raw >= 15},
                "efficiency": {
                    "turns": 100 + seed,
                    "tool_calls": 400,
                    "game_ticks": 50000,
                    "output_tokens": 1000 * (seed + 1),
                    "invalid_action_rate": 0.1,
                    "actions_per_game_minute": 5.0,
                    "wall_clock_seconds": 10.0,
                },
            }
        )
    for i in range(errors):
        rows.append(
            {
                "scenario": "survival/ground-zero-15",
                "seed": 90 + i,
                "episode": f"{name}-e{i}",
                "harness_error": "provider_error",
                "score": None,
            }
        )
    (b / "episodes.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return b


def test_bootstrap_ci_properties():
    lo, hi = bootstrap_ci([0.0, 1.0, 0.5, 0.5, 1.0])
    assert 0 <= lo < 0.7 < hi <= 1
    assert bootstrap_ci([0.4]) == (0.4, 0.4) and bootstrap_ci([0.3, 0.3, 0.3]) == (0.3, 0.3)
    assert bootstrap_ci([0.0, 1.0, 0.5, 0.5, 1.0]) == (lo, hi)  # deterministic


def test_summary_groups_by_scenario_and_model_with_margin_and_efficiency(tmp_path):
    a = mk_bundle(tmp_path, "a", "m1", [15, 15, 8, 20, 12], errors=1)
    b = mk_bundle(tmp_path, "b", "m2", [1, 1, 1])
    s = summarize([a, b])
    rows = {r["model"]: r for r in s["rows"]}
    m1 = rows["m1"]
    assert m1["n"] == 5 and m1["excluded_infra_failures"] == 1
    assert m1["score_mean"] == pytest.approx((1 + 1 + 7 / 14 + 1 + 11 / 14) / 5)
    assert m1["superhuman_margin"] == pytest.approx(
        (5 / 14) / 5
    )  # only the raw=20 seed beats the reference, unclamped
    assert m1["score_ci95"][0] <= m1["score_mean"] <= m1["score_ci95"][1]
    assert m1["output_tokens"] == 3000 and m1["turns"] == 102 and m1["invalid_action_rate"] == 0.1
    assert rows["m2"]["score_mean"] == 0 and rows["m2"]["superhuman_margin"] == 0
    assert [o["model"] for o in s["overall"]] == ["m1", "m2"]
    md = render_markdown(s)
    assert (
        "| survival/ground-zero-15 | m1 [effort=medium] | reference 1 | 5 (+1 infra failures excluded)" in md
        and "Superhuman margin" in md
    )
    json.dumps(s)  # JSON-serialisable
    assert (
        summarize([a], include_errors=True)["rows"][0]["n"] == 5
    )  # error rows have no score and stay out regardless


def test_scenario_sets_and_seed_specs():
    s = load_set("core-v1")
    assert s.id == "core-v1" and "survival/ground-zero-15" in [e.scenario for e in s.entries]
    assert "sets/core-v1" not in list_scenarios()
    assert parse_seeds("5") == [0, 1, 2, 3, 4] and parse_seeds("0,3,7") == [0, 3, 7]
    with pytest.raises(ScenarioError, match="known sets"):
        load_set("nope")


def test_rows_are_model_plus_reasoning_and_different_settings_are_not_merged(tmp_path):
    a = mk_bundle(tmp_path, "a", "m", [15, 15])
    b = mk_bundle(tmp_path, "b", "m", [1, 1])
    meta = json.loads((b / "bundle.json").read_text())
    meta["harness"]["model"]["reasoning"] = {"effort": "high"}
    (b / "bundle.json").write_text(json.dumps(meta))
    s = summarize([a, b])
    assert len(s["rows"]) == 2 and len(s["overall"]) == 2
    md = render_markdown(s)
    assert "m [effort=medium]" in md and "m [effort=high]" in md
