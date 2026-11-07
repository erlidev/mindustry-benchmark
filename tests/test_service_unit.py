"""Turn, budget and lifecycle logic of the game API service against a fake worker (no JVM)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fake_worker import FakeWorker

from mdb.api_types import cap_untrusted
from mdb.episode import Episode, id_ranges, merge_runs
from mdb.manager import EpisodeManager
from mdb.scenario import ScenarioError, load_scenario, parse_scenario
from mdb.scoring import survival_raw


def make_scenario(**timing: Any) -> Any:
    return parse_scenario(
        {
            "id": "test/fake",
            "map": "serpulo/groundZero",
            "rules": {"winWave": 15},
            "timing": {"max_ticks": 20000, "max_turns": 50, "max_tool_calls": 500, **timing},
            "scoring": {"metric": "waves_survived", "target": 15, "idle_baseline": 1, "reference": 15},
        }
    )


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def env(tmp_path: Path):
    clock = Clock()
    workers: list[FakeWorker] = []

    def factory(d: Path) -> FakeWorker:
        w = FakeWorker(d)
        workers.append(w)
        return w

    def make(**timing: Any) -> tuple[Episode, Any, FakeWorker]:
        ep = Episode("ep1", make_scenario(**timing), 3, tmp_path / "ep1", worker_factory=factory, clock=clock)
        ep.start()
        return ep, ep.slots[0], workers[-1]

    return make, clock


def call(ep: Episode, name: str, **args: Any):
    return ep.call_tool(ep.slots[0], name, args)


# ------------------------------------------------------------------------------------------------ lifecycle


def test_lifecycle_requires_briefing(env):
    make, _ = env
    ep, slot, w = make()
    assert ep.phase == "waiting_for_agents"
    r = call(ep, "wait")
    assert r.is_error and r.data["error"]["code"] == "briefing_required"
    assert w.tick == 0  # paused until the briefing
    assert call(ep, "server_info").data["engine"]["version"] == "160.7"
    b = call(ep, "get_briefing")
    assert not b.is_error and ep.phase == "running"
    assert (
        b.data["map"]["untrusted_text"]["name"].endswith("…")
        and len(b.data["map"]["untrusted_text"]["name"]) == 500
    )
    r = call(ep, "wait", max_ticks=100)
    assert r.data["advanced"] == 100 and w.tick == 100


def test_join_timeout_finishes_episode(env):
    make, clock = env
    ep, _, _ = make(join_timeout_seconds=30)
    clock.now += 31
    ep.check_deadlines()
    assert ep.finished and ep.finish_reason == "join_timeout"
    assert call(ep, "wait").data["error"]["code"] == "episode_finished"


def test_unknown_tool_and_invalid_params(env):
    make, _ = env
    ep, _, _ = make()
    call(ep, "get_briefing")
    e = call(ep, "wiat")
    assert (
        e.is_error and e.data["error"]["code"] == "unknown_tool" and "wait" in e.data["error"]["did_you_mean"]
    )
    e = call(ep, "wait", max_ticks="soon")
    assert e.data["error"]["code"] == "invalid_params" and "max_ticks" in e.data["error"]["msg"]
    e = call(ep, "wait", bogus=1)
    assert e.data["error"]["code"] == "invalid_params"


# ------------------------------------------------------------------------------------------------ validate now, apply at the next wait


def test_pending_queue_and_apply_at_next_wait(env):
    make, _ = env
    ep, slot, w = make()
    call(ep, "get_briefing")
    r = call(
        ep,
        "build",
        plans=[
            {"block": "duo", "x": 1, "y": 1},
            {"block": "bad", "x": 2, "y": 2},
            {"block": "duo", "x": 3, "y": 3},
        ],
    )
    assert not r.is_error
    assert r.data["queued"] == 2 and r.data["ids"] == "p1-p2" and r.data["pending"] == 2
    assert r.data["rejected"][0]["i"] == 1 and r.data["rejected"][0]["code"] == "invalid_placement"
    assert w.applied == []  # nothing applied until wait
    # validation of the second call sees the earlier pending actions as a prefix
    call(ep, "move_unit", x=10, y=10)
    validated = [c for c in w.calls if c[0] == "validate_actions"][-1][1]["actions"]
    assert [a["type"] for a in validated] == ["build", "build", "move_unit"]
    s = call(ep, "get_status")
    assert s.data["pending"]["n"] == 3
    res = call(ep, "wait", max_ticks=60)
    assert res.data["applied"] == 3 and len(w.applied) == 3
    assert "pending" not in res.data


def test_dropped_at_apply_reported_in_wait(env):
    make, _ = env
    ep, _, w = make()
    call(ep, "get_briefing")
    call(ep, "build", plans=[{"block": "stale", "x": 1, "y": 1}, {"block": "duo", "x": 2, "y": 2}])
    res = call(ep, "wait", max_ticks=60)
    assert res.data["applied"] == 1
    assert res.data["dropped"][0]["id"] == "p1" and res.data["dropped"][0]["code"] == "invalid_placement"
    assert "DROPPED p1" in res.text
    m = json.loads((ep.run_dir / "actions.jsonl").read_text().splitlines()[0])
    assert m["dropped"] == [{"id": "p1", "code": "invalid_placement"}] and len(m["actions"]) == 1


def test_all_rejected_is_error_with_hints(env):
    make, _ = env
    ep, _, _ = make()
    call(ep, "get_briefing")
    r = call(ep, "build", block="bad", x=1, y=1)
    assert (
        r.is_error
        and r.data["error"]["code"] == "invalid_placement"
        and r.data["error"]["reason"] == "occupied"
    )
    assert call(ep, "get_status").data["left"]["calls_this_turn"] == 48


def test_cancel_plans_drops_pending(env):
    make, _ = env
    ep, slot, _ = make()
    call(ep, "get_briefing")
    call(ep, "build", plans=[{"block": "duo", "x": 1, "y": 1}, {"block": "duo", "x": 40, "y": 40}])
    r = call(ep, "cancel_plans", x=0, y=0, x2=10, y2=10)
    assert r.data["cancelled_pending"] == 1
    assert [p.action["x"] for p in slot.pending if p.tool == "build"] == [40]


def test_build_shorthand_and_conflicts(env):
    make, _ = env
    ep, _, _ = make()
    call(ep, "get_briefing")
    assert call(ep, "build", block="duo", x=1, y=1).data["queued"] == 1
    assert (
        call(ep, "build", block="duo", x=1, y=1, plans=[{"block": "duo", "x": 1, "y": 2}]).data["error"][
            "code"
        ]
        == "invalid_params"
    )
    assert call(ep, "build").data["error"]["code"] == "invalid_params"


# ------------------------------------------------------------------------------------------------ timing costs and budgets


def test_min_advance_and_action_cost(env):
    make, _ = env
    ep, _, w = make()
    call(ep, "get_briefing")
    r = call(ep, "wait", max_ticks=5)
    assert r.data["advanced"] == 30 and "minimum" in r.data["note"]
    for i in range(4):
        call(ep, "build", block="duo", x=i, y=0)
    r = call(ep, "wait", max_ticks=10)
    assert r.data["advanced"] == 30 + 4 * 5  # 30 minimum + 5 per action call
    r = call(ep, "wait", max_ticks=10)
    assert r.data["advanced"] == 30  # cost does not carry over


def test_until_fires_only_after_min_advance(env):
    make, _ = env
    ep, _, w = make()
    call(ep, "get_briefing")
    w.event_script[10] = [{"type": "building_destroyed", "block": "duo", "n": 1, "x": 1, "y": 1}]
    r = call(ep, "wait", max_ticks=600, until={"building_destroyed": True})
    # the event happened inside the 30-tick minimum: the wait stops right after the minimum, not at 600
    assert r.data["advanced"] == 30 and r.data["reason"] == "building_destroyed"
    w.event_script[200] = [{"type": "core_damaged", "x": 1, "y": 1, "lost": 5, "hp": 0.9}]
    r = call(ep, "wait", max_ticks=600, until={"core_damaged": True})
    assert r.data["reason"] == "core_damaged" and r.data["advanced"] == 170


def test_max_wait_capped(env):
    make, _ = env
    ep, _, _ = make()
    call(ep, "get_briefing")
    r = call(ep, "wait", max_ticks=99999)
    assert r.data["advanced"] == 3600 and "capped" in r.data["note"]


def test_max_calls_per_turn_and_actions_per_call(env):
    make, _ = env
    ep, _, _ = make(max_calls_per_turn=5, max_actions_per_call=3)
    call(ep, "get_briefing")
    e = call(ep, "build", plans=[{"block": "duo", "x": i, "y": 0} for i in range(4)])
    assert e.data["error"]["code"] == "too_many_actions"
    for _ in range(4):  # one call already consumed above
        assert not call(ep, "get_map_info").is_error
    e = call(ep, "get_map_info")
    assert e.data["error"]["code"] == "budget_exhausted" and e.data["error"]["budget"] == "calls_per_turn"
    assert not call(ep, "wait", max_ticks=30).is_error  # wait always allowed and resets the counter
    assert not call(ep, "get_map_info").is_error
    assert not call(ep, "notes_read").is_error  # free tools are not counted


def test_turn_limit_finishes_and_scores(env):
    make, _ = env
    ep, _, w = make(max_turns=3)
    call(ep, "get_briefing")
    for _ in range(2):
        assert not call(ep, "wait", max_ticks=30).data.get("finished")
    r = call(ep, "wait", max_ticks=30)
    assert r.data["finished"]["reason"] == "turn_limit"
    assert ep.phase == "recycled" and w.closed
    assert call(ep, "wait").data["error"]["code"] == "episode_finished"
    assert call(ep, "episode_status").data["phase"] == "finished"
    metrics = json.loads((ep.run_dir / "metrics.json").read_text())
    assert metrics["score"]["raw"] == 0 and metrics["finish_reason"] == "turn_limit"
    assert (ep.run_dir / "final.msav").read_bytes() == b"MSAV"
    assert (ep.run_dir / "episode.json").is_file() and (ep.run_dir / "transcript.jsonl").is_file()


def test_tick_limit_clamps_wait(env):
    make, _ = env
    ep, _, w = make(max_ticks=1000)
    call(ep, "get_briefing")
    call(ep, "wait", max_ticks=900)
    r = call(ep, "wait", max_ticks=900)
    assert r.data["advanced"] == 100 and r.data["finished"]["reason"] == "tick_limit" and w.tick == 1000


def test_tool_call_budget(env):
    make, _ = env
    ep, _, _ = make(max_tool_calls=4)
    call(ep, "get_briefing")
    for _ in range(3):
        call(ep, "get_map_info")
    e = call(ep, "get_map_info")
    assert e.data["error"]["code"] == "budget_exhausted" and e.data["error"]["budget"] == "tool_calls"
    assert ep.finished and ep.finish_reason == "tool_call_limit"


def test_game_over_scores_waves(env):
    make, _ = env
    ep, _, w = make()
    call(ep, "get_briefing")
    w.wave = 7
    w.game_over_at = 200
    r = call(ep, "wait", max_ticks=600)
    assert r.data["reason"] == "game_over" and r.data["finished"]["reason"] == "game_over"
    # counter 7 => 6 waves spawned; the last one killed the core => 5 survived
    assert r.data["finished"]["score"]["raw"] == 5
    assert r.data["finished"]["passed"] is False and ep.result["tool_calls_to_pass"] is None


def test_win_scores_target(env):
    make, _ = env
    ep, _, w = make()
    call(ep, "get_briefing")
    w.wave = 15
    w.game_over_at = 40
    w.won = True
    r = call(ep, "wait", max_ticks=600)
    assert r.data["finished"]["score"]["raw"] == 15 and r.data["finished"]["passed"] is True
    # the effort counters: this wait was the third call (get_briefing, wait) and the first turn
    res = ep.result
    assert (
        res["passed"]
        and res["tool_calls_to_pass"] == 2
        and res["turns_to_pass"] == 1
        and res["ticks_to_pass"] == ep.tick
    )


def test_resign_ends_single_slot_episode(env):
    make, _ = env
    ep, _, _ = make()
    call(ep, "get_briefing")
    r = call(ep, "resign")
    assert r.data["finished"] and ep.finish_reason == "resigned"


def test_turn_deadline_forces_min_wait(env):
    make, clock = env
    ep, slot, w = make(turn_deadline_seconds=100)
    call(ep, "get_briefing")
    call(ep, "build", block="duo", x=1, y=1)
    clock.now += 99
    ep.check_deadlines()
    assert w.tick == 0
    clock.now += 2
    ep.check_deadlines()
    assert w.tick == 35 and ep.forced_turns == 1  # min advance 30 + 5 for the one action call, applied too
    assert len(w.applied) == 1
    r = call(ep, "get_status")
    assert "turn_deadline" in r.data["notice"]
    assert "notice" not in call(ep, "get_status").data
    log = [json.loads(line) for line in (ep.run_dir / "transcript.jsonl").read_text().splitlines()]
    assert any(x.get("event") == "turn_deadline" for x in log)
    ep.check_deadlines()  # not re-triggered within the same expired turn
    assert w.tick == 35


def test_reconnect_same_token_resumes(tmp_path):
    mgr = EpisodeManager(tmp_path, worker_factory=FakeWorker)
    ep = mgr.create(make_scenario(), 1)
    tok = ep.slots[0].token
    mgr.call(tok, "get_briefing", {})
    mgr.call(tok, "notes_write", {"text": "plan A"})
    mgr.call(tok, "wait", {"max_ticks": 100})
    # a "new connection" is just another call with the same bearer token: state is unchanged
    s = mgr.call(tok, "get_status", {})
    assert s.data["tick"] == 100 and s.data["notes"] == "plan A" and s.data["turn"] == 2


def test_capacity_limit(tmp_path):
    mgr = EpisodeManager(tmp_path, worker_factory=FakeWorker, max_active=1)
    mgr.create(make_scenario(), 1)
    with pytest.raises(Exception, match="capacity"):
        mgr.create(make_scenario(), 2)


# ------------------------------------------------------------------------------------------------ digest, notes, untrusted text


def test_digest_rates_and_changes_only(env):
    make, _ = env
    ep, _, w = make()
    call(ep, "get_briefing")
    r1 = call(ep, "wait", max_ticks=600)
    assert "next_waves" in r1.data  # first digest shows the wave list
    r2 = call(ep, "wait", max_ticks=600)
    assert "next_waves" not in r2.data and "power" not in r2.data and "units" not in r2.data
    assert r2.data["rate"]["copper"] == 360  # the fake earns 1 copper per 10 ticks = 360 per minute
    w.wave = 2
    r3 = call(ep, "wait", max_ticks=60)
    assert "next_waves" in r3.data  # changed
    full = call(ep, "get_status", full=True)
    assert "cores" in full.data and "next_waves" in full.data and full.data["item_cap"] == 4000


def test_notes_limit_and_digest(env):
    make, _ = env
    ep, _, _ = make()
    call(ep, "get_briefing")
    assert call(ep, "notes_write", text="x" * 8192).data["bytes"] == 8192
    e = call(ep, "notes_write", text="more", append=True)
    assert e.data["error"]["code"] == "notes_too_large"
    call(ep, "notes_write", text="short plan")
    assert call(ep, "get_status").data["notes"] == "short plan"
    call(ep, "notes_write", text="y" * 5000)
    n = call(ep, "get_status").data["notes"]
    assert len(n) < 1400 and "notes_read" in n
    assert call(ep, "notes_read").data["notes"] == "y" * 5000


def test_untrusted_text_capped_in_objectives(env):
    make, _ = env
    ep, _, w = make()
    call(ep, "get_briefing")
    w.objectives = [{"type": "Item", "untrusted_text": "z" * 900}]
    r = call(ep, "get_status")
    assert len(r.data["objectives"][0]["untrusted_text"]) == 500
    assert cap_untrusted({"a": [{"untrusted_text": {"name": "q" * 600}}]})["a"][0]["untrusted_text"][
        "name"
    ].endswith("…")


def test_transcript_has_every_call_with_tick(env):
    make, _ = env
    ep, _, _ = make()
    call(ep, "get_briefing")
    call(ep, "wait", max_ticks=60)
    call(ep, "build", block="bad", x=1, y=1)
    rows = [json.loads(line) for line in (ep.run_dir / "transcript.jsonl").read_text().splitlines()]
    rows = [r for r in rows if "tool" in r]
    assert [r["tool"] for r in rows] == ["get_briefing", "wait", "build"]
    assert (
        rows[1]["tick"] == 0
        and rows[1]["tick_after"] == 60
        and rows[2]["error"]["code"] == "invalid_placement"
    )


def test_keyframes_every_ten_turns(env):
    make, _ = env
    ep, _, _ = make()
    call(ep, "get_briefing")
    for _ in range(10):
        call(ep, "wait", max_ticks=30)
    assert (ep.run_dir / "keyframes" / "turn-0010.msav").is_file()


# ------------------------------------------------------------------------------------------------ pure helpers


def test_id_ranges():
    assert id_ranges([3, 4, 5, 9]) == "p3-p5,p9"
    assert id_ranges([1]) == "p1"


def test_merge_runs():
    b = [{"block": "conveyor", "x": x, "y": 5, "rot": 0, "hp": 1} for x in range(3, 9)] + [
        {"block": "duo", "x": 1, "y": 1, "hp": 1}
    ]
    rest, runs = merge_runs(b)
    assert rest == [{"block": "duo", "x": 1, "y": 1, "hp": 1}]
    assert runs == [{"block": "conveyor", "from": [3, 5], "to": [8, 5], "n": 6, "rot": 0}]


def test_scoring_formulas():
    assert survival_raw(wave=1, won=False, lost=True, target=15) == 0
    assert survival_raw(wave=6, won=False, lost=False, target=15) == 5
    assert survival_raw(wave=20, won=False, lost=False, target=15) == 15


# ------------------------------------------------------------------------------------------------ scenario files


def test_ground_zero_scenario_loads():
    sc = load_scenario("survival/ground-zero-15")
    assert sc.map == "groundZero" and sc.rules["winWave"] == 15 and sc.rules["waveTimer"] is True
    assert sc.scoring.target == 15 and sc.slots[0].team == "sharded"


@pytest.mark.parametrize(
    "bad, msg",
    [
        ({"id": "x", "map": "m", "mode": "pvpp"}, "mode"),
        ({"id": "x", "map": "m", "timeing": {}}, "did you mean timing"),
        ({"id": "x", "map": "m", "timing": {"max_turns": 0}}, "max_turns"),
        ({"id": "x", "map": "m", "rules": {"fog": True}}, "fog"),
        ({"id": "x", "map": "m", "scoring": {"metric": "points"}}, "metric"),
        ({"map": "m"}, "id"),
    ],
)
def test_scenario_validation_errors(bad, msg):
    with pytest.raises(ScenarioError, match=msg):
        parse_scenario(bad)


def test_no_ore_rejection_hints_nearest_ore(env):
    make, _ = env
    ep, _, _ = make()
    call(ep, "get_briefing")
    r = call(ep, "build", block="noore", x=1, y=1)
    assert r.is_error and r.data["error"]["nearest_ore"] == {"item": "copper", "x": 129, "y": 49, "dist": 6}
    assert "nearest ore: copper at (129,49)" in r.text


def test_rates_available_on_first_wait_after_briefing(env):
    make, _ = env
    ep, _, _ = make()
    call(ep, "get_briefing")
    r = call(ep, "wait", max_ticks=600)
    assert r.data["rate"]["copper"] == 360 and r.data["core_pct"] == 100 and r.data["me"]["hp_pct"] == 100


def test_rates_paused_while_building(env):
    make, _ = env
    ep, _, _ = make()
    call(ep, "get_briefing")
    call(ep, "build", block="duo", x=1, y=1)
    r = call(ep, "wait", max_ticks=600)
    assert "rate" not in r.data and "rate_paused" in r.data and "rates paused" in r.text
    r = call(ep, "wait", max_ticks=600)
    assert r.data["rate"]["copper"] == 360 and "rate_paused" not in r.data
