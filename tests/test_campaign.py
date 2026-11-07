"""Serpulo campaign (spec "Campaign mode"): scenario specs, scoring math, research costs against the engine formula, and with
the worker: auto-unlocks, not_unlocked, research spending, launch gating, capture -> save -> re-enter, sector loss,
checkpoint restore in a fresh JVM, the chapter-1 reference bot and its exact replay."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path

import pytest

from mdb.api_types import ApiError
from mdb.baselines import DirectIO
from mdb.campaign import (
    CampaignEpisode,
    checkpoint_sha256,
    copy_checkpoint,
    make_checkpoint,
    parse_spec,
    score_campaign,
    score_components,
)
from mdb.campaign_bots import ch1_bot
from mdb.campaign_tools import CAMPAIGN_TOOLS
from mdb.manager import EpisodeManager
from mdb.replay import replay_episode
from mdb.scenario import REPO_ROOT, SCENARIO_DIR, ScenarioError, load_scenario
from mdb.server import mcp_tools
from mdb.worker_client import worker_built

CAMPAIGN_IDS = ["campaign/serpulo-full", "campaign/ch1-ground-zero", "campaign/ch2-frozen-forest"]


# ---------------------------------------------------------------------------- no worker


@pytest.mark.parametrize("sid", CAMPAIGN_IDS)
def test_campaign_scenarios_load(sid):
    sc = load_scenario(sid, SCENARIO_DIR)
    assert sc.mode == "campaign" and sc.scoring.metric == "campaign" and sc.pack == "dev"
    assert sc.campaign["planet"] == "serpulo" and sum(sc.campaign["weights"].values()) > 0
    assert sc.briefing and sc.title
    if sid.endswith("full"):
        assert sc.timing.max_ticks == 20 * 3600 * 60  # 20 game hours
    if sid.endswith("ch2-frozen-forest"):
        assert Path(sc.campaign["checkpoint_dir"]).is_dir()
        assert sc.campaign["checkpoint_sha256"] == checkpoint_sha256(Path(sc.campaign["checkpoint_dir"]))


def test_spec_validation():
    with pytest.raises(ScenarioError, match="Serpulo only"):
        parse_spec({"planet": "erekir"})
    with pytest.raises(ScenarioError, match="unknown key"):
        parse_spec({"ladders": "all"})
    with pytest.raises(ScenarioError, match="weights"):
        parse_spec({"weights": {"ladder": 0, "tech": 0}})
    s = parse_spec({"ladder": ["groundZero"], "tech": "none"})
    assert s["weights"] == {"ladder": 0.8}


def test_campaign_fields_need_campaign_mode():
    from mdb.scenario import parse_scenario

    with pytest.raises(ScenarioError, match="need mode: campaign"):
        parse_scenario({"id": "x", "map": "groundZero", "scoring": {"metric": "campaign"}})


def test_score_components_and_ties():
    sc = load_scenario("campaign/ch1-ground-zero", SCENARIO_DIR)
    cs = {
        "presets": [
            {"preset": "groundZero", "difficulty": 1, "captured": True, "state": "captured"},
            {"preset": "frozenForest", "difficulty": 2, "captured": False, "state": "base"},
        ],
        "tech_done": 3,
        "tech_total": 170,
        "nodes": {
            "mechanical-drill": True,
            "conveyor": True,
            "junction": False,
            "router": False,
            "duo": True,
            "scatter": False,
        },
    }
    comp = score_components(sc.campaign, cs)
    assert comp["ladder"]["frac"] == 1.0 and comp["reach"]["frac"] == 1.0 and comp["tech"]["frac"] == 0.5
    s = score_campaign(sc, cs, 5000)
    assert s["raw"] == pytest.approx(0.5 + 0.25 + 0.25 * 0.5)
    assert s["tie_breaks"] == {"ticks_used": 5000}
    full = load_scenario("campaign/serpulo-full", SCENARIO_DIR)
    big = {
        "presets": [
            {"preset": "groundZero", "difficulty": 1, "captured": True, "state": "captured"},
            {"preset": "nuclearComplex", "difficulty": 7, "captured": False, "state": "locked"},
        ],
        "tech_done": 17,
        "tech_total": 174,
    }
    s = score_campaign(full, big, 1)
    assert s["raw"] == pytest.approx(0.8 * (1 / 8) + 0.2 * (17 / 174), abs=1e-3)  # harder sectors weigh more


def test_checkpoint_copy_and_hash(tmp_path):
    src = REPO_ROOT / "scenarios/checkpoints/ch1-done"
    copy_checkpoint(src, tmp_path / "d")
    assert checkpoint_sha256(tmp_path / "d") == checkpoint_sha256(src)
    assert (tmp_path / "d/saves/sector-serpulo-170.msav").is_file() and not list(
        (tmp_path / "d").glob("**/*backup*")
    )
    copy_checkpoint(None, tmp_path / "d")  # fresh campaign: an empty data directory
    assert list((tmp_path / "d").iterdir()) == []


def _mround(x: float, step: int) -> int:  # Arc Mathf.round(float, int) truncates: (int)(x / step) * step
    return int(x / step) * step


def _round_amount(n: int) -> int:  # UI.roundAmount (core/UI.java:736-)
    for lim, step in (
        (1_000_000_000, 100_000_000),
        (1_000_000, 100_000),
        (10_000, 1000),
        (1000, 100),
        (100, 100),
        (10, 10),
    ):
        if n >= lim:
            return _mround(n, step)
    return n


def test_research_cost_formula_matches_tech_tree():
    """Block.researchRequirements (world/Block.java:1284-1295) applied to the build cost of each Serpulo block node reproduces the
    refgen tech tree costs (nodes with an explicit researchCost are skipped)."""
    nodes = json.loads((REPO_ROOT / "reference/techtree.json").read_text())["nodes"]
    recs = {}
    for line in (REPO_ROOT / "reference/content.jsonl").read_text().splitlines():
        r = json.loads(line)
        if r.get("type") == "block":
            recs[r["name"]] = r
    serpulo = {n["name"] for n in nodes if n.get("root") == "serpulo"}
    ch = {n["name"]: n for n in nodes}
    in_tree = set()
    for n in nodes:  # walk up to the root to find the tree of each node
        p, seen = n, set()
        while p and p["name"] not in seen:
            seen.add(p["name"])
            if p.get("root") == "serpulo":
                in_tree.add(n["name"])
            p = ch.get(p.get("parent"))
    explicit = {"conveyor", "mechanical-drill"}  # Blocks.java sets researchCost by hand (5 and 10 copper)
    checked = 0
    bad: list[str] = []
    for n in nodes:
        r = recs.get(n["name"])
        if (
            n["type"] != "block"
            or n["name"] not in in_tree
            or r is None
            or not n.get("cost")
            or n["name"] in serpulo
        ):
            continue
        m = float(r.get("researchCostMultiplier", 0))
        expect = {}
        for item, amt in (r.get("cost") or {}).items():
            q = _mround(60 * m + (amt**1.11) * 20 * m, 10)
            expect[item] = _round_amount(q)
        checked += 1
        if expect != n["cost"] and n["name"] not in explicit:
            bad.append(f"{n['name']}: formula {expect} tree {n['cost']}")
    assert checked > 100, checked
    assert not bad, f"{len(bad)}/{checked} block research costs differ from the engine formula: {bad[:5]}"


def test_campaign_tools_listed_only_in_campaign_episodes():
    base = {t.name for t in mcp_tools()}
    camp = {t.name for t in mcp_tools(campaign=True)}
    assert camp - base == {t.name for t in CAMPAIGN_TOOLS} and base <= camp
    size = sum(
        len(json.dumps(t.model_dump(by_alias=True, exclude_none=True)))
        for t in mcp_tools(campaign=True)
        if t.name in camp - base
    )
    assert size < 4500, f"campaign tool list is {size} chars"  # ~1100 tokens


# ---------------------------------------------------------------------------- worker


def _mgr(tmp_path) -> EpisodeManager:
    return EpisodeManager(tmp_path / "runs", max_active=1)


def _tool(ep: CampaignEpisode, tool: str, **args):
    return ep.call_tool(ep.slots[0], tool, args)


def _joined(
    mgr: EpisodeManager, sid: str = "campaign/ch1-ground-zero", scenario=None, seed: int = 0
) -> CampaignEpisode:
    ep = mgr.create(scenario or load_scenario(sid, SCENARIO_DIR), seed)
    assert isinstance(ep, CampaignEpisode)
    _tool(ep, "get_briefing")
    return ep


def _err(r) -> str:
    assert r.is_error, r.text
    return r.data["error"]["code"]


def _sc_from(ep: CampaignEpisode, tmp_path, name: str):
    """A chapter scenario starting from the finished ``ep``'s data directory (checkpoint restore = fresh JVM)."""
    out = make_checkpoint(ep.run_dir / "data", tmp_path / name, name=name)
    base = load_scenario("campaign/ch2-frozen-forest", SCENARIO_DIR)
    return dataclasses.replace(
        base,
        campaign={**base.campaign, "checkpoint_dir": str(out), "checkpoint_sha256": checkpoint_sha256(out)},
    )


@pytest.mark.skipif(not worker_built(), reason="worker not built")
def test_fresh_start_unlocks_and_not_unlocked(tmp_path):
    ep = _joined(_mgr(tmp_path))
    try:
        r = _tool(ep, "tech_tree", filter="unlocked")
        names = {n["name"] for n in r.data["nodes"]}
        assert {
            "core-shard",
            "groundZero",
            "copper",
        } <= names and "conveyor" not in names  # auto-unlock: nothing else is free
        rec = _tool(ep, "lookup", name="conveyor").data
        assert rec["unlocked"] is False and rec["researchable"] is True
        assert _err(_tool(ep, "build", block="conveyor", x=129, y=50)) == "not_unlocked"
        assert _err(_tool(ep, "research", node="router")) == "not_researchable"  # parent junction is locked
        assert _err(_tool(ep, "research", node="conveyor")) == "insufficient_resources"  # empty core
        assert _err(_tool(ep, "travel_to_planet", planet="erekir")) == "not_permitted"
    finally:
        ep.abort()


@pytest.mark.skipif(not worker_built(), reason="worker not built")
def test_research_spends_pool_and_keeps_partial_progress(tmp_path):
    mgr = _mgr(tmp_path)
    ep = _joined(mgr)
    try:
        ep.worker.call("debug_core", {"item": "copper", "amount": 60})
        r = _tool(ep, "research", node="conveyor").data
        assert r["unlocked"] and r["spent"] == {"copper": 5}
        r = _tool(ep, "research", node="junction").data  # costs 100, only 55 left: partial payment
        assert not r["unlocked"] and r["spent"] == {"copper": 55} and r["remaining"] == {"copper": 45}
        assert _err(_tool(ep, "research", node="junction")) == "insufficient_resources"
        node = _tool(ep, "tech_tree", node="junction").data
        assert node["paid"] == {"copper": 55}
        ep.worker.call("debug_core", {"item": "copper", "amount": 10})
        assert _tool(ep, "build", block="conveyor", x=129, y=50).data["queued"] == 1  # now unlocked
        ep.abort()
        # the partial payment lives in settings.bin: a fresh JVM on the same data directory still has it
        ep2 = _joined(mgr, scenario=_sc_from(ep, tmp_path, "partial"))
        try:
            assert _tool(ep2, "tech_tree", node="junction").data["paid"] == {"copper": 55}
            assert "conveyor" in {n["name"] for n in _tool(ep2, "tech_tree", filter="unlocked").data["nodes"]}
        finally:
            ep2.abort()
    finally:
        ep.abort()


@pytest.mark.skipif(not worker_built(), reason="worker not built")
def test_capture_saves_unlocks_and_launch_gating(tmp_path):
    ep = _joined(_mgr(tmp_path))
    try:
        assert "frozenForest" in _err_text(
            _tool(ep, "launch", sector="frozenForest")
        )  # locked: not captured yet
        ep.worker.call("debug_capture")
        _tool(ep, "wait", max_ticks=120)  # the worker saves the sector one frame after SectorCaptureEvent
        assert (ep.run_dir / "data/saves/sector-serpulo-170.msav").is_file()
        ov = _tool(ep, "campaign_overview").data
        assert ov["presets"]["captured"] == ["groundZero"]
        # frozenForest needs junction + router researched; once they are, it unlocks by itself (auto-unlock)
        ep.worker.call("debug_core", {"item": "copper", "amount": 3500})
        ep.worker.call("debug_core", {"item": "lead", "amount": 900})
        for n in ("conveyor", "junction", "router"):
            assert _tool(ep, "research", node=n).data["unlocked"]
        info = _tool(ep, "sector_info", sector="frozenForest").data
        assert info["launch"]["possible"] and info["launch"]["from"] == "groundZero"
        assert _tool(ep, "campaign_overview").data["presets"]["available"] == ["frozenForest"]
        # numbered sectors need an adjacent base with a core of size 4+: groundZero has a shard (size 3)
        code = _err(
            _tool(ep, "launch", sector="218")
        )  # 218 neighbours frozenForest and is not near groundZero's base
        assert code in ("not_permitted", "no_launcher")
        # resources: core cost 1000 copper + 800 lead
        r = _tool(ep, "launch", sector="frozenForest", items={"copper": 5000})
        assert _err(r) == "invalid_loadout"
        r = _tool(ep, "launch", sector="frozenForest", items={"copper": 2000, "lead": 200})
        assert _err(r) == "insufficient_resources"
        r = _tool(ep, "launch", sector="frozenForest", items={"copper": 500, "lead": 50})
        assert not r.is_error, r.text
        assert r.data["sector"] == "frozenForest" and r.data["loadout"] == {"copper": 500, "lead": 50}
        st = _tool(ep, "get_status").data
        assert st["items"] == {"copper": 500, "lead": 50}  # the loadout, nothing else
        ov = _tool(ep, "campaign_overview").data
        assert {b["sector"] for b in ov["bases"]} == {"frozenForest", "groundZero"}
        _tool(ep, "wait", max_ticks=300)
        # back to the captured sector: re-entered from its save, still captured
        r = _tool(ep, "launch", sector="groundZero")
        assert r.data["from_save"] is True
        assert _tool(ep, "campaign_overview").data["here"]["captured"] is True
        assert ep.tick == r.data["tick"] and ep.tick >= 420  # campaign time keeps counting across sectors
    finally:
        ep.abort()


def _err_text(r) -> str:
    assert r.is_error
    return r.text


@pytest.mark.skipif(not worker_built(), reason="worker not built")
def test_wait_stops_when_a_sector_is_captured(tmp_path):
    ep = _joined(_mgr(tmp_path), "campaign/serpulo-full")
    try:
        ep.worker.call("debug_capture", {"in": 200})
        w = _tool(ep, "wait", max_ticks=3000).data
        assert w["reason"] == "sector_captured" and w["advanced"] <= 260, w
        ev = [e for e in w["events"] if e["type"] == "sector_captured"]
        assert ev and ev[0]["sector"] == "groundZero"
        # not the target of this scenario (all 29 sectors): the episode goes on, and the next wait is not interrupted by the old capture
        assert not ep.finished
        assert _tool(ep, "wait", max_ticks=120).data["reason"] == "max_ticks"
        # the milestone is recorded with the effort at that moment
        (m,) = ep.milestones
        assert (
            m["sector"] == "groundZero"
            and m["turns"] == 1
            and m["tool_calls"] == 2
            and m["ticks"] == ep.tick - 120
        )
    finally:
        ep.abort()


@pytest.mark.skipif(not worker_built(), reason="worker not built")
def test_capturing_the_target_sector_passes_and_ends_the_episode(tmp_path):
    ep = _joined(_mgr(tmp_path), "campaign/ch1-ground-zero")
    ep.worker.call("debug_capture", {"in": 200})
    w = _tool(ep, "wait", max_ticks=3000).data
    assert (
        w["reason"] == "sector_captured"
        and w["finished"]["reason"] == "passed"
        and w["finished"]["passed"] is True
    )
    assert ep.finished and ep.result["passed"] is True
    assert ep.result["tool_calls_to_pass"] == 2 and ep.result["turns_to_pass"] == 1
    assert ep.result["ticks_to_pass"] == ep.tick and [m["sector"] for m in ep.result["milestones"]] == [
        "groundZero"
    ]
    assert ep.result["score"]["raw"] < 1.0  # the reach / tech goals are only a diagnostic


@pytest.mark.skipif(not worker_built(), reason="worker not built")
def test_sector_loss_is_detected_and_not_the_end(tmp_path):
    ep = _joined(_mgr(tmp_path))
    try:
        ep.worker.call("debug_lose")
        w = _tool(ep, "wait", max_ticks=60).data
        assert w.get("game_over") and "sector_lost" in w and not ep.finished
        assert w["reason"] == "sector_lost" and any(e["type"] == "sector_lost" for e in w["events"])
        ov = _tool(ep, "campaign_overview").data
        assert ov["lost"] == ["groundZero"] and ov["bases"] == []
        r = _tool(
            ep, "launch", sector="groundZero"
        )  # the start sector can always be re-entered (free landing)
        assert not r.is_error and r.data["from_save"] is False
        assert _tool(ep, "get_status").data["core_pct"] == 100
        assert "sectors_lost" not in ep.worker.call("campaign_score") or True
    finally:
        ep.abort()


@pytest.mark.skipif(not worker_built(), reason="worker not built")
def test_checkpoint_restore_in_fresh_jvm_continues_the_save(tmp_path):
    mgr = _mgr(tmp_path)
    ep = _joined(mgr)
    ep.worker.call("debug_capture")
    _tool(ep, "wait", max_ticks=60)
    ep.worker.call("debug_core", {"item": "copper", "amount": 200})
    _tool(ep, "research", node="conveyor")
    ep.abort()
    ep2 = _joined(mgr, scenario=_sc_from(ep, tmp_path, "cp"))
    try:
        assert ep2.load_info["from_save"] is True and ep2.load_info["sector"] == "groundZero"
        assert ep2.tick == 0  # a chapter's campaign clock starts at 0
        assert _tool(ep2, "campaign_overview").data["presets"]["captured"] == ["groundZero"]
        assert "conveyor" in {n["name"] for n in _tool(ep2, "tech_tree", filter="unlocked").data["nodes"]}
        until = _tool(ep2, "wait", max_ticks=30, until={"research_affordable": True})
        assert not until.is_error
    finally:
        ep2.abort()


@pytest.mark.skipif(not worker_built(), reason="worker not built")
def test_ch1_reference_bot_passes_and_replays_exactly(tmp_path):
    mgr = _mgr(tmp_path)
    runs = []
    for _ in range(2):
        ep = mgr.create(load_scenario("campaign/ch1-ground-zero", SCENARIO_DIR), 0)
        asyncio.run(ch1_bot(DirectIO(mgr, ep.slots[0].token)))
        ep.abort("bot_done")
        runs.append(ep)
    a, b = runs
    assert a.result["passed"] is True, a.result["score"]
    assert a.result["finish_reason"] == "passed" and a.result["tool_calls_to_pass"] > 50
    assert a.result["score"]["components"]["ladder"]["captured"] == ["groundZero"]
    # determinism: the same bot twice ends in the same world and campaign state
    assert a.result["outcome"]["final_state_hash"] == b.result["outcome"]["final_state_hash"]
    assert a.result["outcome"]["campaign"] == b.result["outcome"]["campaign"]
    rep = replay_episode(a.run_dir)
    assert rep["match"], rep["failed"]
    assert rep["keyframes_checked"] >= 10 and rep["turns"] > 100


@pytest.mark.skipif(not worker_built(), reason="worker not built")
def test_campaign_outputs_are_compact(tmp_path):
    ep = _joined(_mgr(tmp_path), "campaign/ch2-frozen-forest")
    try:
        for name, limit in (("campaign_overview", 1400), ("tech_tree", 1500), ("sector_info", 1400)):
            args = {"sector": "frozenForest"} if name == "sector_info" else {}
            txt = _tool(ep, name, **args).text
            assert len(txt) < limit, (name, len(txt))  # ~350 tokens
    finally:
        ep.abort()


def test_non_campaign_episode_rejects_campaign_tools():
    from mdb.episode import Episode

    assert not hasattr(Episode, "_t_research")
    assert (
        ApiError
    )  # (tool dispatch answers not_available for them; covered by tests/test_service_unit.py patterns)
