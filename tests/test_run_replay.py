"""Real-engine checks: `mdb run` (mock provider) end to end, and `mdb replay` reproduces idle and reference episodes exactly."""

from __future__ import annotations

import asyncio
import json
import shutil

from mcp_helpers import needs_worker, service  # noqa: F401

from harness.providers import resolve_model
from mdb.baselines import play as bot_play
from mdb.replay import replay_episode
from mdb.run import OperatorClient, ScenarioSet, SetEntry, run_bundle
from mdb.scenario import load_scenario

pytestmark = needs_worker


def _bot(service, bot):  # noqa: F811
    ep = service.manager.create(load_scenario("survival/ground-zero-15"), 0, extra_info={"bot": bot})
    asyncio.run(bot_play(service.agent_url, ep.slots[0].token, bot))
    if not ep.finished:
        ep.abort("bot_done")
    return ep


def test_replay_idle_run_matches_exactly(service):  # noqa: F811
    ep = _bot(service, "idle")
    rep = replay_episode(ep.run_dir)
    assert rep["match"], rep["failed"]
    assert rep["replayed_outcome"]["final_state_hash"] == ep.result["outcome"]["final_state_hash"]


def test_replay_reference_baseline_matches_exactly_and_detects_tampering(service):  # noqa: F811
    ep = _bot(service, "reference")
    assert ep.result["score"]["raw"] >= 14
    rep = replay_episode(ep.run_dir)
    assert rep["match"], rep["failed"]
    assert rep["keyframes_checked"] >= 10 and rep["turns"] > 100
    # a log with the first turn's build orders removed must not reproduce
    bad = ep.run_dir.parent / (ep.id + "-tampered")
    shutil.copytree(ep.run_dir, bad, ignore=shutil.ignore_patterns("data", "replay-data"))
    rows = [json.loads(x) for x in (bad / "actions.jsonl").read_text().splitlines()]
    i = next(k for k, r in enumerate(rows) if len(r["actions"]) > 3)
    rows[i]["actions"] = rows[i]["actions"][: len(rows[i]["actions"]) // 2]
    rows[i]["submitted"] = None
    (bad / "actions.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    assert not replay_episode(bad)["match"]


def test_mdb_run_with_mock_builder_then_replay(service, tmp_path):  # noqa: F811
    op = OperatorClient(service.operator_url, service.op_token)
    sset = ScenarioSet("t", "", (SetEntry("survival/ground-zero-15"),))
    cfg = resolve_model("mock-builder")
    bundle = asyncio.run(
        run_bundle(
            op,
            service.operator_url,
            sset,
            "mock-builder",
            cfg,
            [0],
            results_dir=tmp_path,
            log=lambda *_: None,
        )
    )
    row = json.loads((bundle / "episodes.jsonl").read_text().splitlines()[0])
    assert (
        row["score"]["raw"] >= 1
        and row["efficiency"]["output_tokens"] > 0
        and row["efficiency"]["actions_attempted"] > 0
    )
    rep = replay_episode(__import__("pathlib").Path(row["run_dir"]))
    assert rep["match"], rep["failed"]
