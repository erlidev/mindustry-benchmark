"""Reference harness: context policy, provider adapters (fake SDK objects), retries, and a full mock-provider run over MCP.

No JVM: the service runs on the fake worker. Real-engine runs (``mdb run`` + ``mdb replay``) are in test_run_replay.py.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from fake_worker import FakeWorker
from mcp_helpers import free_port

from harness.agent import TokenReporter, play
from harness.context import FULL_TURNS, Context, summarize_older
from harness.prompt import SYSTEM_PROMPT
from harness.providers import resolve_model
from harness.providers.anthropic_ import from_anthropic, to_anthropic_messages
from harness.providers.mock import MockProvider
from harness.providers.openai_chat import from_chat, to_chat_messages
from harness.providers.openai_responses import from_responses, to_responses_input
from harness.types import Completion, Msg, ToolCall, ToolResult
from mdb.manager import EpisodeManager
from mdb.server import Service


def step_ctx(ctx: Context, n_turns: int) -> None:
    for i in range(n_turns):
        c = Completion(
            text=f"think {i}",
            calls=[ToolCall(f"c{i}a", "build", {"x": i}), ToolCall(f"c{i}b", "wait", {"max_ticks": 300})],
        )
        ctx.add_step(
            c,
            [ToolResult(f"c{i}a", "build", f"queued {i}"), ToolResult(f"c{i}b", "wait", f"digest {i}")],
            turn_over=True,
        )


# ------------------------------------------------------------------------------------------------ context policy


def test_context_keeps_last_eight_turns_in_full_and_reduces_older_to_calls():
    ctx = Context("BRIEF")
    step_ctx(ctx, 12)
    msgs = ctx.messages()
    assert msgs[0].role == "user" and "BRIEF" in msgs[0].text
    # turns 1..4 are older: only their own calls, no results, no reasoning text
    assert "T1: build" in msgs[0].text and "T4: build" in msgs[0].text and "T5" not in msgs[0].text
    assert "queued 0" not in msgs[0].text and "think 0" not in msgs[0].text and "digest" not in msgs[0].text
    # the last 8 turns (5..12) are full: assistant + tool results alternate, the current digest is the last result
    rest = msgs[1:] + []
    assert [m.role for m in rest[:2]] == ["assistant", "tool"]
    assert (
        len([m for m in rest if m.role == "assistant"]) == FULL_TURNS + 0
    )  # + the empty in-progress turn adds none
    assert rest[-1].results[-1].text == "digest 11"
    assert any(m.text == "think 4" for m in rest) and not any(m.text == "think 3" for m in rest)


def test_context_first_request_is_briefing_only_and_raw_blobs_live_one_turn():
    ctx = Context("B")
    assert [m.role for m in ctx.messages()] == ["user"] and "Begin" in ctx.messages()[0].text
    c1 = Completion(calls=[ToolCall("a", "get_status", {})], raw=["blob1"])
    ctx.add_step(c1, [ToolResult("a", "get_status", "s")], turn_over=False)
    assert ctx.messages()[1].raw == ["blob1"]  # in-progress turn keeps the provider blob (thinking blocks)
    c2 = Completion(calls=[ToolCall("b", "wait", {})], raw=["blob2"])
    ctx.add_step(c2, [ToolResult("b", "wait", "d")], turn_over=True)
    assert all(
        m.raw is None for m in ctx.messages()
    )  # completed turns are rebuilt from neutral text and calls


def test_older_call_arguments_are_capped():
    t = Context("b")
    t.add_step(Completion(calls=[ToolCall("a", "build", {"plans": ["x" * 5000]})]), [], turn_over=True)
    assert len(summarize_older(t.done)) < 800


def test_nudge_message_follows_a_text_only_response():
    ctx = Context("b")
    ctx.add_step(Completion(text="hmm"), [], turn_over=False, nudge="call a tool")
    roles = [m.role for m in ctx.messages()]
    assert roles == ["user", "assistant", "user"]


# ------------------------------------------------------------------------------------------------ provider adapters


def test_anthropic_conversion_roundtrip_and_usage():
    msgs = [
        Msg("user", "brief"),
        Msg("assistant", "go", [ToolCall("t1", "build", {"x": 1})]),
        Msg("tool", results=[ToolResult("t1", "build", "queued"), ToolResult("t2", "wait", "bad", True)]),
        Msg("user", "nudge"),
    ]
    out = to_anthropic_messages(msgs)
    assert [m["role"] for m in out] == [
        "user",
        "assistant",
        "user",
    ]  # tool results + nudge merged into one user message
    assert out[1]["content"][1] == {"type": "tool_use", "id": "t1", "name": "build", "input": {"x": 1}}
    assert out[2]["content"][0]["type"] == "tool_result" and out[2]["content"][1]["is_error"] is True
    assert out[2]["content"][2]["text"] == "nudge"
    resp = NS(
        content=[
            NS(type="thinking", thinking="plan", signature="sig"),
            NS(type="text", text="ok"),
            NS(type="tool_use", id="u1", name="wait", input={"max_ticks": 5}),
        ],
        usage=NS(output_tokens=77, input_tokens=10, cache_read_input_tokens=5, cache_creation_input_tokens=0),
        stop_reason="tool_use",
    )
    c = from_anthropic(resp)
    assert c.calls[0].name == "wait" and c.usage.output_tokens == 77 and c.usage.input_tokens == 15
    assert [b["type"] for b in c.raw] == ["thinking", "text", "tool_use"] and c.reasoning == "plan"
    # replayed raw blocks (thinking with signature) are sent back as given
    assert to_anthropic_messages([Msg("assistant", calls=c.calls, raw=c.raw)])[0]["content"] == c.raw


def test_openai_responses_conversion():
    items = to_responses_input(
        [
            Msg("user", "b"),
            Msg("assistant", "t", [ToolCall("c1", "wait", {"max_ticks": 3})]),
            Msg("tool", results=[ToolResult("c1", "wait", "done")]),
        ]
    )
    assert items[1] == {"role": "assistant", "content": "t"}
    assert items[2]["type"] == "function_call" and json.loads(items[2]["arguments"]) == {"max_ticks": 3}
    assert items[3] == {"type": "function_call_output", "call_id": "c1", "output": "done"}

    def item(**kw):
        return NS(model_dump=lambda exclude_none=True, d=kw: dict(d), **kw)

    resp = NS(
        output=[
            item(type="reasoning", id="r1", summary=[NS(text="why")], encrypted_content="enc"),
            item(type="function_call", call_id="c9", name="wait", arguments='{"max_ticks": 9}', id="fc1"),
        ],
        usage=NS(
            output_tokens=300,
            input_tokens=40,
            output_tokens_details=NS(reasoning_tokens=250),
            input_tokens_details=NS(cached_tokens=8),
        ),
        status="completed",
    )
    c = from_responses(resp)
    assert (
        c.calls[0].args == {"max_ticks": 9}
        and c.usage.reasoning_tokens == 250
        and c.usage.output_tokens == 300
    )
    assert c.raw[0]["type"] == "reasoning" and c.reasoning == "why"


def test_openai_chat_conversion_and_bad_json_arguments():
    out = to_chat_messages(
        "SYS",
        [
            Msg("user", "b"),
            Msg("assistant", "", [ToolCall("c", "wait", {})]),
            Msg("tool", results=[ToolResult("c", "wait", "ok")]),
        ],
    )
    assert (
        out[0] == {"role": "system", "content": "SYS"}
        and out[2]["tool_calls"][0]["function"]["name"] == "wait"
    )
    assert out[3] == {"role": "tool", "tool_call_id": "c", "content": "ok"}
    msg = NS(content=None, tool_calls=[NS(id="x", function=NS(name="wait", arguments="{oops"))])
    resp = NS(
        choices=[NS(message=msg, finish_reason="length")],
        usage=NS(completion_tokens=12, prompt_tokens=3, completion_tokens_details=None),
    )
    c = from_chat(resp)
    assert c.truncated and "_invalid_json" in c.calls[0].args and c.usage.output_tokens == 12


def test_model_registry():
    cfg = resolve_model("claude-sonnet-5-5")
    assert cfg["provider"] == "anthropic" and cfg["reasoning"]["effort"] == "medium"
    assert resolve_model("mock-idle")["provider"] == "mock"
    with pytest.raises(KeyError, match="did you mean claude-sonnet-5-5"):
        resolve_model("claude-sonet-5-5")


def test_system_prompt_states_the_fixed_rules():
    assert "untrusted_text" in SYSTEM_PROMPT and "PAUSED" in SYSTEM_PROMPT and "wait" in SYSTEM_PROMPT


# ------------------------------------------------------------------------------------------------ full loop over MCP (fake worker)


@pytest.fixture()
def svc():
    mgr = EpisodeManager(Path(tempfile.mkdtemp()), max_active=2, worker_factory=lambda d: FakeWorker(d))
    s = Service(mgr, port=free_port(), operator_port=free_port())
    s.start_in_thread()
    yield s
    s.stop()


def run_play(svc, ep, provider, **kw):
    rep = TokenReporter(svc.operator_url, svc.op_token, ep.id)

    async def sleep(_s):  # no real backoff in tests
        return None

    return asyncio.run(
        play(
            svc.agent_url,
            ep.slots[0].token,
            provider,
            max_output_tokens=1234,
            reporter=rep,
            log_path=ep.run_dir / "harness.jsonl",
            sleep=sleep,
            **kw,
        )
    )


def test_mock_run_reports_tokens_per_turn_and_logs(svc):
    ep = svc.manager.create("survival/ground-zero-15", 1, overrides={"timing": {"max_turns": 5}})
    prov = MockProvider("builder")
    res = run_play(svc, ep, prov)
    assert res.episode_finished and res.stop == "finished" and ep.finish_reason == "turn_limit"
    assert all(r[3] == 1234 for r in prov.requests)  # output cap passed to every call
    assert all(r[0] == SYSTEM_PROMPT for r in prov.requests)
    assert {t.name for t in prov.requests[0][1]} >= {
        "build",
        "wait",
        "get_status",
        "notes_write",
    }  # MCP tools only
    rows = [json.loads(x) for x in (ep.run_dir / "tokens.jsonl").read_text().splitlines()]
    assert [r["turn"] for r in rows] == [1, 2, 3, 4, 5]
    eff = ep.result["efficiency"]
    assert eff["output_tokens"] == sum(r["output_tokens"] for r in rows) == res.usage.output_tokens
    assert (
        json.loads((ep.run_dir / "metrics.json").read_text())["efficiency"]["output_tokens"]
        == eff["output_tokens"]
    )
    log = [json.loads(x) for x in (ep.run_dir / "harness.jsonl").read_text().splitlines()]
    assert {e["event"] for e in log} >= {"model_call", "model_response", "turn", "end"}
    # the second turn's request carries the first turn in full (results included)
    second = prov.requests[3][2]
    assert any(m.role == "tool" for m in second)


def test_provider_errors_are_retried_without_touching_budgets(svc):
    ep = svc.manager.create("survival/ground-zero-15", 1, overrides={"timing": {"max_turns": 2}})
    prov = MockProvider("idle", fail_first=3)
    res = run_play(svc, ep, prov)
    assert res.retries == 3 and res.episode_finished
    assert (
        ep.result["efficiency"]["turns"] == 2 and ep.result["efficiency"]["tool_calls"] == 3
    )  # briefing + 2 waits


def test_fatal_provider_error_ends_the_run_flagged(svc):
    ep = svc.manager.create("survival/ground-zero-15", 1)
    res = run_play(svc, ep, MockProvider("idle", fatal=True))
    assert res.stop == "provider_error" and not res.episode_finished and "fatal" in (res.error or "")
    ep.abort()


def test_text_only_responses_are_nudged_then_the_run_stops(svc):
    ep = svc.manager.create("survival/ground-zero-15", 1)
    prov = MockProvider(lambda m, n: "I think I will wait.")
    res = run_play(svc, ep, prov)
    assert res.stop == "harness_stalled" and res.model_calls == 6
    assert prov.requests[1][2][-1].role == "user" and "did not call a tool" in prov.requests[1][2][-1].text
    ep.abort()


def test_run_bundle_writes_rows_config_and_leaderboard(svc, tmp_path):
    from mdb.leaderboard import render_markdown, summarize
    from mdb.run import OperatorClient, ScenarioSet, SetEntry, run_bundle

    op = OperatorClient(svc.operator_url, svc.op_token)
    sset = ScenarioSet("t", "", (SetEntry("survival/ground-zero-15", {"timing": {"max_turns": 3}}),))
    cfg = resolve_model("mock-idle")
    bundle = asyncio.run(
        run_bundle(
            op,
            svc.operator_url,
            sset,
            "mock-idle",
            cfg,
            [0, 1, 2],
            results_dir=tmp_path,
            concurrency=2,
            log=lambda *_: None,
        )
    )
    meta = json.loads((bundle / "bundle.json").read_text())
    assert meta["harness"]["system_prompt_sha256"] and meta["harness"]["model"]["provider"] == "mock"
    rows = [json.loads(x) for x in (bundle / "episodes.jsonl").read_text().splitlines()]
    assert sorted(r["seed"] for r in rows) == [0, 1, 2] and all(
        r["efficiency"]["output_tokens"] for r in rows
    )
    ep_dir = bundle / "episodes" / rows[0]["episode"]
    assert (ep_dir / "metrics.json").is_file() and (
        ep_dir / "run" / "episode.json"
    ).is_file()  # link to runs/
    # the recorded harness config is also in every episode.json
    ej = json.loads((Path(rows[0]["run_dir"]) / "episode.json").read_text())
    assert (
        ej["harness_config"]["system_prompt_sha256"] == meta["harness"]["system_prompt_sha256"]
        and ej["model"] == "mock-idle"
    )
    s = summarize([bundle])
    assert s["rows"][0]["n"] == 3 and s["rows"][0]["output_tokens"] > 0
    assert "mock-idle" in render_markdown(s)
