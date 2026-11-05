"""The idle and reference bots play ground-zero-15 through the real MCP endpoint; scoring must separate them."""

from __future__ import annotations

import asyncio

from mcp_helpers import needs_worker, service  # noqa: F401

from mdb.baselines import play
from mdb.scenario import load_scenario

pytestmark = needs_worker


def test_idle_scores_low_reference_scores_high(service):  # noqa: F811
    sc = load_scenario("survival/ground-zero-15")
    idle = service.manager.create(sc, 0, extra_info={"bot": "idle"})
    asyncio.run(play(service.agent_url, idle.slots[0].token, "idle"))
    assert idle.finished and idle.finish_reason == "game_over"
    assert idle.result["score"]["raw"] <= 3

    ref = service.manager.create(sc, 0, extra_info={"bot": "reference"})
    asyncio.run(play(service.agent_url, ref.slots[0].token, "reference"))
    assert ref.finished
    assert ref.result["score"]["raw"] >= 14, ref.result
    assert ref.result["score"]["normalized"] > 0.9
    assert ref.result["efficiency"]["invalid_action_rate"] < 0.1
    assert ref.result["efficiency"]["turns"] < sc.timing.max_turns
    # outputs per episode
    for name in (
        "transcript.jsonl",
        "actions.jsonl",
        "episode.json",
        "metrics.json",
        "final.msav",
        "initial.msav",
    ):
        assert (ref.run_dir / name).is_file(), name
    assert list((ref.run_dir / "keyframes").glob("turn-*.msav"))
    assert idle.result["score"]["raw"] < ref.result["score"]["raw"]
