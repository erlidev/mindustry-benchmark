"""Leaderboard aggregation: pass rates with Wilson CIs, effort to pass, error exclusion, scenario-set loading."""

from __future__ import annotations

import json

import pytest

from mdb.leaderboard import bootstrap_ci, render_markdown, row_passed, summarize, wilson_ci
from mdb.run import load_set, parse_seeds
from mdb.scenario import ScenarioError, list_scenarios


def mk_bundle(tmp_path, name, model, raws, *, errors=0):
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
        passed = raw >= 15
        rows.append(
            {
                "scenario": "survival/ground-zero-15",
                "seed": seed,
                "episode": f"{name}-{seed}",
                "run_dir": "",
                "passed": passed,
                "tool_calls_to_pass": 300 + 10 * seed if passed else None,
                "turns_to_pass": 90 + seed if passed else None,
                "ticks_to_pass": 50000 if passed else None,
                "score": {"raw": raw, "metric": "waves_survived", "target": 15, "passed": passed},
                "outcome": {"won": passed},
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


def test_wilson_interval():
    lo, hi = wilson_ci(5, 5)
    assert hi == 1.0 and 0.5 < lo < 0.6
    lo, hi = wilson_ci(0, 5)
    assert lo == 0.0 and 0.4 < hi < 0.5
    lo, hi = wilson_ci(3, 5)
    assert lo < 0.6 < hi
    assert wilson_ci(0, 0)[0] != wilson_ci(0, 0)[0]  # nan


def test_old_rows_without_a_pass_flag_are_derived_from_their_score():
    assert row_passed({"score": {"metric": "waves_survived", "raw": 15, "target": 15}})
    assert not row_passed({"score": {"metric": "waves_survived", "raw": 14, "target": 15}})
    assert row_passed({"score": {"metric": "attack", "raw": 1.4}})
    assert not row_passed({"score": {"metric": "item_rate", "raw": 500}})
    assert not row_passed({"passed": False, "score": {"metric": "attack", "raw": 1.4}})


def test_summary_groups_by_scenario_and_model_with_pass_rate_and_effort(tmp_path):
    a = mk_bundle(tmp_path, "a", "m1", [15, 15, 8, 20, 12], errors=1)
    b = mk_bundle(tmp_path, "b", "m2", [1, 1, 1])
    s = summarize([a, b])
    rows = {r["model"]: r for r in s["rows"]}
    m1 = rows["m1"]
    assert m1["n"] == 5 and m1["excluded_infra_failures"] == 1
    assert m1["passes"] == 3 and m1["pass_rate"] == pytest.approx(0.6)  # raw 15, 15 and 20 reach the target
    assert m1["pass_ci95"][0] <= 0.6 <= m1["pass_ci95"][1]
    assert m1["median_tool_calls_to_pass"] == 310  # seeds 0, 1, 3 -> 300, 310, 330
    assert m1["median_turns_to_pass"] == 91 and m1["raw_mean"] == pytest.approx(14.0)
    assert m1["output_tokens"] == 3000 and m1["turns"] == 102 and m1["invalid_action_rate"] == 0.1
    assert rows["m2"]["pass_rate"] == 0 and rows["m2"]["median_tool_calls_to_pass"] is None
    assert [o["model"] for o in s["overall"]] == ["m1", "m2"]
    assert s["overall"][0]["passes"] == 3 and s["overall"][0]["scenarios_all_seeds_passed"] == 0
    md = render_markdown(s)
    assert (
        "| survival/ground-zero-15 | m1 [effort=medium] | reference 1 | 5 (+1 infra failures excluded) | 3 | 60.0% |"
        in md
    )
    assert "Median tool calls to pass" in md and "Superhuman" not in md and "Wilson" in md
    json.dumps(s)  # JSON-serialisable
    assert (
        summarize([a], include_errors=True)["rows"][0]["n"] == 5
    )  # error rows have no score and stay out regardless


def test_campaign_milestones_are_aggregated_per_sector(tmp_path):
    b = mk_bundle(tmp_path, "c", "m1", [15, 8])
    rows = [json.loads(x) for x in (b / "episodes.jsonl").read_text().splitlines()]
    rows[0]["milestones"] = [
        {"sector": "groundZero", "tool_calls": 100, "turns": 20, "ticks": 40000},
        {"sector": "frozenForest", "tool_calls": 300, "turns": 60, "ticks": 140000},
    ]
    rows[1]["milestones"] = [{"sector": "groundZero", "tool_calls": 140, "turns": 25, "ticks": 50000}]
    (b / "episodes.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    e = summarize([b])["rows"][0]
    assert e["milestones"]["groundZero"] == {
        "captured_in": 2,
        "of": 2,
        "median_tool_calls": 120,
        "median_ticks": 45000,
    }
    assert e["milestones"]["frozenForest"]["captured_in"] == 1
    assert "### Campaign milestones" in render_markdown(summarize([b]))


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


# ------------------------------------------------------------------------------------------------ lanes and reference usage


def mk_run(tmp_path, name, *, declared=None, extra=None, seed=0, raw=10, ref_by_tool=None, tool_calls=100):
    run = tmp_path / "runs" / name
    run.mkdir(parents=True)
    ep = {"id": name, "scenario": {}, "seed": seed, **(extra or {})}
    if declared:
        ep["declared"] = declared
    eff = {"turns": 10, "tool_calls": tool_calls, "game_ticks": 1000, "invalid_action_rate": 0.0}
    if ref_by_tool is not None:
        eff["reference_calls"] = sum(ref_by_tool.values())
        eff["reference_by_tool"] = ref_by_tool
    metrics = {
        "episode": name,
        "scenario": "survival/ground-zero-15",
        "pack": "dev",
        "seed": seed,
        "finish_reason": "game_over",
        "outcome": {"won": False},
        "passed": False,
        "tool_calls_to_pass": None,
        "score": {"raw": raw, "metric": "waves_survived", "target": 15, "passed": False},
        "efficiency": eff,
    }
    if declared:
        metrics["declared"] = declared
    (run / "episode.json").write_text(json.dumps(ep))
    (run / "metrics.json").write_text(json.dumps(metrics))
    return run


def test_import_runs_makes_a_self_reported_bundle_and_the_leaderboard_separates_lanes(tmp_path):
    from mdb.importruns import ImportRunsError, import_runs

    decl = {
        "track": "self_reported",
        "model": "gpt-x",
        "harness": "codex",
        "harness_version": "0.9",
        "web": "off",
    }
    runs = [
        mk_run(
            tmp_path,
            f"hand-{i}",
            declared=decl,
            seed=i,
            raw=5 + i,
            ref_by_tool={"lookup": 3, "read_manual": 1},
        )
        for i in range(3)
    ]
    bundles = import_runs(runs, tmp_path / "results")
    assert len(bundles) == 1
    meta = json.loads((bundles[0] / "bundle.json").read_text())
    assert (
        meta["lane"] == "self_reported"
        and meta["declared"]["web"] == "off"
        and meta["harness"]["version"] == "0.9"
    )
    verified = mk_bundle(tmp_path, "v", "m1", [15, 8, 10])
    s = summarize([verified, bundles[0]])
    lanes = {r["lane"] for r in s["rows"]}
    assert lanes == {"verified", "self_reported"}
    sr = next(r for r in s["rows"] if r["lane"] == "self_reported")
    assert sr["web"] == "off" and sr["n"] == 3 and sr["reference_usage"]["calls_per_episode"] == 4
    assert abs(sr["reference_usage"]["share"] - 0.04) < 1e-9
    assert sr["reference_usage"]["by_tool"] == {"lookup": 3, "read_manual": 1}
    assert [r["lane"] for r in s["rows"]] == ["verified", "self_reported"]  # verified first, never merged
    md = render_markdown(s)
    assert "## Verified (operator-run)" in md and "## Self-reported" in md
    assert md.index("## Verified") < md.index("## Self-reported") and "Reference-tool usage" in md
    # an episode with no declared setup cannot be placed in either lane
    with pytest.raises(ImportRunsError, match="no declared setup"):
        import_runs([mk_run(tmp_path, "anon")], tmp_path / "results2")
    # ... unless the importer declares it
    (b,) = import_runs(
        [mk_run(tmp_path, "anon2")], tmp_path / "results3", over={"model": "m", "harness": "h"}
    )
    assert json.loads((b / "bundle.json").read_text())["declared"]["web"] == "undeclared"


def test_operator_run_bundles_are_verified_and_reference_usage_falls_back_to_the_transcript(tmp_path):
    b = mk_bundle(tmp_path, "a", "m1", [15, 8])
    assert summarize([b])["rows"][0]["lane"] == "verified"
    run = tmp_path / "old-run"
    run.mkdir()
    (run / "transcript.jsonl").write_text(
        "\n".join(
            json.dumps(e)
            for e in [
                {"event": "joined"},
                {"tool": "get_briefing"},
                {"tool": "lookup"},
                {"tool": "lookup"},
                {"tool": "search_reference"},
                {"tool": "wait"},
            ]
        )
    )
    from mdb.leaderboard import episode_reference_usage

    u = episode_reference_usage({"run_dir": str(run), "efficiency": {"tool_calls": 5}})
    assert u == {"calls": 3, "tool_calls": 5, "by_tool": {"lookup": 2, "search_reference": 1}}
    assert episode_reference_usage({"efficiency": {}}) is None


def test_mlog_metric_name_is_reserved_with_an_explanation():
    from mdb.scenario import parse_scenario

    with pytest.raises(ScenarioError, match="mlog-only track"):
        parse_scenario({"id": "x", "map": "serpulo/groundZero", "scoring": {"metric": "mlog"}})
    with pytest.raises(ScenarioError, match="not implemented"):
        parse_scenario({"id": "x", "map": "serpulo/groundZero", "scoring": {"metric": "mlogg"}})


def test_max_episodes_defaults_and_auto_means_cpu_cores(monkeypatch):
    import argparse

    from mdb.cli import cpu_cores, max_episodes_arg

    assert max_episodes_arg("3") == 3 and max_episodes_arg("auto") == cpu_cores() >= 1
    with pytest.raises(argparse.ArgumentTypeError):
        max_episodes_arg("0")
    with pytest.raises(argparse.ArgumentTypeError):
        max_episodes_arg("many")
