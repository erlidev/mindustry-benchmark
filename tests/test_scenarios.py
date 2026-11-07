"""Public development pack: every scenario loads, baselines are fresh, scoring math, private-pack mounting, and (with the worker)
that the scripted reference bots score and replay exactly on a lab and an attack scenario."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import pytest
from mcp_helpers import service  # noqa: F401

from mdb import scoring
from mdb.baselines import fingerprint_parts, play, stale_parts
from mdb.refbots import reference_bot_for
from mdb.replay import replay_episode
from mdb.run import load_set
from mdb.scenario import (
    PRIVATE_ENV,
    SCENARIO_DIR,
    ScenarioError,
    list_scenarios,
    load_baselines,
    load_scenario,
)
from mdb.worker_client import worker_built

EASY = [e.scenario for e in load_set("core-v1").entries]
PACK = EASY
IDLE_ONLY = {"attack/perilous-harbor"}  # no reference bot (owner decision: pass/fail scoring)
# The generic survival reference bot does not hold Frozen Forest (13 of 15 waves on every seed): the scenario is not shown to be
# passable by a script yet (docs/scenarios.md "Sanity baselines"). Remove it from this set when a bot passes.
REFERENCE_DOES_NOT_PASS = {"survival/frozen-forest-15"}


def test_pack_composition():
    assert len(PACK) == len(set(PACK))
    fam = {p.split("/")[0] for p in PACK}
    assert fam == {"lab", "survival", "attack"}
    assert sum(p.startswith("lab/") for p in PACK) >= 4
    assert sum(p.startswith("survival/") for p in PACK) >= 4
    assert sum(p.startswith("attack/") for p in EASY) >= 1
    # campaign scenarios are their own family (set campaign-v1, tests/test_campaign.py)
    assert set(PACK) == {x for x in list_scenarios(SCENARIO_DIR) if not x.startswith("campaign/")}


@pytest.mark.parametrize("sid", PACK)
def test_scenario_loads_is_public_and_has_sanity_baselines(sid):
    sc = load_scenario(sid, SCENARIO_DIR)
    assert sc.pack == "dev" and sc.briefing and sc.title
    if sc.map.endswith(".msav"):
        assert Path(sc.map_file).is_file() and sc.map_sha256
    if sc.mode == "attack":
        assert sc.team_rules.get("crux", {}).get("infiniteResources") is True, (
            "attack scenarios set the enemy's team rules explicitly (engine quirk, spec)"
        )
    # baselines.json (mdb baseline generate) records the sanity runs: the idle bot fails every scenario, the reference bot passes it
    # (official-map attack scenarios may have no reference bot). They are regression data, not part of the score.
    b = load_baselines(SCENARIO_DIR)[sid]
    kinds = ("idle",) if sid in IDLE_ONLY else ("idle", "reference")
    for kind in kinds:
        assert len(b[kind]["seeds"]) >= 3 and len(b[kind]["passed"]) == len(b[kind]["seeds"])
    assert not any(b["idle"]["passed"]), f"{sid}: the idle bot must not pass"
    if sid not in IDLE_ONLY:
        if sid in REFERENCE_DOES_NOT_PASS:
            assert not any(b["reference"]["passed"]), (
                f"{sid}: now passes; drop it from REFERENCE_DOES_NOT_PASS"
            )
        else:
            assert all(b["reference"]["passed"]), f"{sid}: the reference bot should pass"
        assert reference_bot_for(sc) is not None  # built-in registry or scenarios/bots.py


def test_scoring_attack_orders_wins_above_partial_credit():
    kw = {"max_ticks": 36000}
    assert scoring.attack_raw(won=False, removed_fraction=0.9, ticks=36000, **kw) < scoring.attack_raw(
        won=True, removed_fraction=1.0, ticks=36000, **kw
    )
    fast = scoring.attack_raw(won=True, removed_fraction=1.0, ticks=3000, **kw)
    slow = scoring.attack_raw(won=True, removed_fraction=1.0, ticks=30000, **kw)
    assert 1.0 <= slow < fast <= 2.0


def test_production_window_uses_last_minutes_only():
    # 10 game minutes, 60 items/min for the first 5 minutes, then 120/min
    period, series = 60, []
    total = 0
    for i in range(601):
        series.append(total)
        total += 1 if i < 300 else 2
    stats = {
        "tick": 36000,
        "tick0": 0,
        "period": period,
        "delivered": {"graphite": series},
        "delivered_now": {"graphite": series[-1]},
        "power": {"produced": [100.0] * 601, "needed": [30.0] * 601},
    }
    p = scoring.production_stats(stats, ("graphite",), 18000)
    assert p["item_rate"] == pytest.approx(120.0, rel=0.01)
    assert p["power_avg"] == 100.0 and p["power_surplus_avg"] == 70.0
    assert p["window_ticks"] == 18000


def test_pass_conditions_per_metric():
    gz = load_scenario("survival/ground-zero-15", SCENARIO_DIR)
    base = {"wave": 15, "won": True, "lost": False, "core_hp": 1.0}
    assert scoring.is_passed(gz, base)
    assert not scoring.is_passed(gz, {**base, "won": False, "wave": 9})  # not there yet
    assert not scoring.is_passed(gz, {**base, "won": False, "lost": True})  # core destroyed
    atk = load_scenario("attack/fungal-pass", SCENARIO_DIR)
    assert scoring.is_passed(atk, {"won": True}) and not scoring.is_passed(
        atk, {"won": False, "enemy": {"removed_fraction": 0.9}}
    )
    lab = load_scenario("lab/graphite-chain", SCENARIO_DIR)
    prod = {"window_full": True, "item_rate": lab.scoring.target, "power_avg": 0.0}
    assert scoring.is_passed(lab, {"production": prod})
    assert not scoring.is_passed(lab, {"production": {**prod, "item_rate": lab.scoring.target - 1}})
    assert not scoring.is_passed(
        lab, {"production": {**prod, "window_full": False}}
    )  # the rate must hold over a full window
    s = scoring.score_episode(lab, {"production": {**prod, "item_rate": 5.0}, "core_hp": 1.0})
    assert s["passed"] is False and s["raw"] == 5.0  # the raw metric stays as a diagnostic


def test_outcome_tracker_values_buildings_by_cost():
    tr = scoring.OutcomeTracker()
    tr.absorb(
        [
            {"type": "building_destroyed", "block": "duo", "n": 2},
            {"type": "building_destroyed", "block": "copper-wall", "n": 3},
            {"type": "built", "blocks": {"mechanical-drill": 4}},
            {"type": "game_over", "winner": "crux", "won": False, "tick": 900},
        ]
    )
    sc = load_scenario("survival/ground-zero-15", SCENARIO_DIR)
    out = tr.outcome(sc, wave=5, core_hp=0.0, tick=900, stats=None)
    assert out["buildings_lost"] == 5 and out["lost_value"] == 2 * 35 + 3 * 6 and out["built_value"] == 48
    assert out["lost"] and not out["won"]
    s = scoring.score_episode(sc, out)
    assert s["tie_breaks"]["building_value_lost"] == 88 and s["raw"] == 3


def test_private_pack_is_mounted_from_the_environment(tmp_path, monkeypatch):
    priv = tmp_path / "private-pack"
    (priv / "survival").mkdir(parents=True)
    (priv / "maps").mkdir()
    shutil.copy(SCENARIO_DIR / "maps" / "lab-graphite.msav", priv / "maps" / "secret.msav")
    (priv / "survival" / "secret-1.yaml").write_text(
        "id: survival/secret-1\nmap: maps/secret.msav\nbriefing: x\nscoring: {metric: waves_survived, target: 3}\nrules: {winWave: 3}\n"
    )
    with pytest.raises(ScenarioError):
        load_scenario("survival/secret-1")  # not mounted yet
    monkeypatch.setenv(PRIVATE_ENV, str(priv))
    sc = load_scenario("survival/secret-1")
    assert sc.pack == "private" and Path(sc.map_file).is_file()
    assert "survival/secret-1" in list_scenarios() and "survival/secret-1" not in list_scenarios(SCENARIO_DIR)
    assert load_scenario("lab/graphite-chain").pack == "dev"  # public ids still resolve
    # a private pack ships its own reference bots next to its scenarios (bots.py with REFERENCE_BOTS)
    (priv / "bots.py").write_text(
        "async def bot(io):\n    return {}\n\nREFERENCE_BOTS = {'survival/secret-1': bot}\n"
    )
    assert reference_bot_for(sc).__name__ == "bot"


@pytest.mark.parametrize(
    "sid",
    ["lab/graphite-chain", "attack/fungal-pass", "survival/stained-mountains-10"],
)
@pytest.mark.skipif(not worker_built(), reason="worker not built")
def test_reference_bot_passes_idle_fails_and_replays_exactly(service, sid):  # noqa: F811
    sc = load_scenario(sid, SCENARIO_DIR)
    idle = service.manager.create(sc, 1, extra_info={"bot": "idle"})
    asyncio.run(play(service.agent_url, idle.slots[0].token, "idle"))
    if not idle.finished:
        idle.abort("bot_done")
    assert idle.result["passed"] is False and idle.result["tool_calls_to_pass"] is None
    ref = service.manager.create(sc, 1, extra_info={"bot": "reference"})
    asyncio.run(play(service.agent_url, ref.slots[0].token, reference_bot_for(sc)))
    if not ref.finished:
        ref.abort("bot_done")
    assert ref.result["passed"] is True, ref.result["score"]
    assert ref.result["tool_calls_to_pass"] and ref.result["ticks_to_pass"]
    assert ref.result["efficiency"]["invalid_action_rate"] < 0.1
    rep = replay_episode(ref.run_dir)
    assert rep["match"], rep["failed"]


@pytest.mark.parametrize("name", ["attack-outpost", "attack-legion"])
@pytest.mark.skipif(not worker_built(), reason="worker not built")
def test_mapgen_reproduces_the_checked_in_maps(tmp_path, name):
    import argparse

    from mdb.cli import cmd_mapgen
    from mdb.worker_client import WorkerClient

    assert cmd_mapgen(argparse.Namespace(out=str(tmp_path), only=name)) == 0
    hashes = []
    with WorkerClient(tmp_path / "data") as w:
        for f in (SCENARIO_DIR / "maps" / f"{name}.msav", tmp_path / f"{name}.msav"):
            w.load(str(f), "attack", {"waves": False, "fog": False}, 0)
            hashes.append(w.state_hash()["state_hash"])
    assert hashes[0] == hashes[1], "regenerated map differs from the checked-in one"


@pytest.mark.parametrize("sid", [x for x in EASY if x.startswith("attack/")])
@pytest.mark.skipif(not worker_built(), reason="worker not built")
def test_enemy_turrets_of_attack_scenarios_are_loaded_and_shoot(tmp_path, sid):
    """Regression (docs/scenarios.md "Enemy turrets"): the first attack maps had enemy turrets without ammo. On the official maps almost
    every enemy item turret holds ammo shortly after the load, and an unarmed agent structure inside a loaded turret's range is shelled."""
    from mdb.worker_client import WorkerClient

    sc = load_scenario(sid, SCENARIO_DIR)
    with WorkerClient(
        tmp_path / "data", jvm_args=("-XX:+UseSerialGC", "-Xmx512m", "-Dmdb.debug.rpc=true")
    ) as w:
        w.load(sc.map, "attack", sc.rules, 0, team_rules=sc.team_rules)
        w.step(900)
        turrets = [
            t for t in w.call("debug_turrets", {"team": "crux"}) if t["block"] not in ("wave", "tsunami")
        ]
        assert turrets
        armed = [t for t in turrets if t["total_ammo"] > 0 or t["block"] in ("arc", "lancer")]
        assert len(armed) >= 0.6 * len(turrets), (
            f"{sid}: only {len(armed)} of {len(turrets)} enemy turrets have ammo"
        )
        t = next(t for t in armed if t["block"] in ("duo", "salvo"))
        gx, gy = int(t["x"] + 5), int(t["y"])
        w.call("debug_place", {"placements": [{"block": "copper-wall", "x": gx, "y": gy, "team": "sharded"}]})
        w.step(1800)
        wall = w.call("debug_building", {"x": gx, "y": gy})
        assert wall.get("hp") is None or wall["hp"] < wall["max_hp"], (
            "the loaded enemy turret did not hit a wall in range"
        )


def test_fingerprint_covers_bots_engine_and_worker(monkeypatch):
    sc = load_scenario("survival/ground-zero-15", SCENARIO_DIR)
    base = fingerprint_parts(sc)
    assert set(base) == {"scenario", "bots", "engine", "worker"}
    from mdb import baselines

    for name, part in (
        ("_bot_sources", "bots"),
        ("_engine_sources", "engine"),
        ("_worker_sources", "worker"),
    ):
        orig = getattr(baselines, name)
        monkeypatch.setattr(baselines, name, lambda *a, _o=orig: [*_o(*a), b"edited"])
        changed = {k for k, v in fingerprint_parts(sc).items() if v != base[k]}
        assert changed == {part}, (name, changed)
        monkeypatch.setattr(baselines, name, orig)
    stale = {"fingerprint": "x", "fingerprint_parts": {**base, "bots": "old"}}
    assert stale_parts(stale, sc) == ["bots"]
