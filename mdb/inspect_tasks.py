"""Inspect AI tasks for the Systems track (spec: "Running other harnesses").

Each scenario is an Inspect task (``mdb_scenario``), a scenario set is a task over (scenario x seed) samples (``mdb_set``).
Per sample the solver creates an episode through the operator API, hands the agent the slot's MCP URL and token, lets the
agent play, then makes sure the episode is over; the scorer reads the episode's ``metrics.json`` (through the operator API,
or the run directory when it is local) and returns the normalized score with the efficiency metrics as metadata.

Agents (``agent=``):

* ``claude_code`` / ``codex_cli``: ``inspect_swe`` agents running in Inspect's Docker sandbox with the MCP server attached;
  the sandbox is ``docker/compose.yaml`` (internal network, the only way out is a forwarder to the MCP endpoint; the model
  API is reached through Inspect's bridge on the host, so the sandbox needs no provider egress).
* ``reference``: the reference harness (``harness/``) run as an in-process solver, for smoke tests and for cross-checking
  the harness under Inspect. No sandbox. Needs ``reference_model`` (a ``harness/models.yaml`` id, or ``mock-idle``).

Environment: ``MDB_OPERATOR_URL`` (default http://127.0.0.1:8751/operator/v1), ``MDB_OPERATOR_TOKEN`` (or the token file in
``MDB_RUNS``/``runs``), ``MDB_SANDBOX_MCP_URL`` (the MCP URL as seen from inside the sandbox, default
``http://mcp-gateway:8750/mcp/v1``). Run: ``inspect eval mdb/inspect_tasks.py@mdb_set -T scenario_set=core-v1 -T agent=claude_code
--model anthropic/claude-sonnet-5-5`` (docs/harness.md).
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from inspect_ai import Task, task
from inspect_ai.agent import as_solver
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.scorer import Score, Target, mean, scorer, stderr
from inspect_ai.solver import Generate, Solver, TaskState, solver
from inspect_ai.tool import MCPServerConfigHTTP

from harness.prompt import TASK_PROMPT
from mdb.run import OperatorClient, SetEntry, load_set, parse_seeds
from mdb.scenario import REPO_ROOT

DEFAULT_OPERATOR_URL = "http://127.0.0.1:8751/operator/v1"
DEFAULT_SANDBOX_MCP_URL = "http://mcp-gateway:8750/mcp/v1"
COMPOSE_FILE = str(REPO_ROOT / "docker" / "compose.yaml")
AGENTS = ("claude_code", "codex_cli", "reference")


def operator_from_env() -> OperatorClient:
    url = os.environ.get("MDB_OPERATOR_URL", DEFAULT_OPERATOR_URL)
    token = os.environ.get("MDB_OPERATOR_TOKEN")
    if not token:
        f = Path(os.environ.get("MDB_RUNS", REPO_ROOT / "runs")) / ".operator_token"
        if not f.is_file():
            raise RuntimeError(
                f"no operator token: set MDB_OPERATOR_TOKEN or start `mdb serve` (creates {f})"
            )
        token = f.read_text().strip()
    return OperatorClient(url, token)


# ---------------------------------------------------------------------------------------------- solver


def build_agent(kind: str, mcp: MCPServerConfigHTTP, **opts: Any) -> Any:
    """The Inspect agent for ``kind``, with the slot's MCP server attached."""
    if kind == "claude_code":
        from inspect_swe import claude_code

        # only the MCP tools: every built-in tool of the CLI is disallowed (no shell, no web, no files)
        return claude_code(
            mcp_servers=[mcp],
            disallowed_tools=[
                "Bash",
                "Edit",
                "Write",
                "Read",
                "Glob",
                "Grep",
                "WebFetch",
                "WebSearch",
                "NotebookEdit",
                "Task",
                "TodoWrite",
            ],
            **opts,
        )
    if kind == "codex_cli":
        from inspect_swe import codex_cli

        return codex_cli(mcp_servers=[mcp], web_search="disabled", sandbox_mode="read-only", **opts)
    raise ValueError(f"unknown agent '{kind}'; one of {', '.join(AGENTS)}")


@solver
def mdb_episode(
    agent: str = "claude_code",
    *,
    sandbox_mcp_url: str | None = None,
    reference_model: str | None = None,
    agent_options: dict[str, Any] | None = None,
) -> Solver:
    """Create the sample's episode, let the agent play it, end it. The episode id lands in ``state.metadata``."""

    async def solve(state: TaskState, generate: Generate) -> TaskState:
        op = operator_from_env()
        scenario, seed = state.metadata["scenario"], int(state.metadata["seed"])
        info = {"harness": agent, "runner": "inspect", "model": reference_model or str(state.model)}
        created = await asyncio.to_thread(op.create, scenario, seed, state.metadata.get("overrides"), info)
        eid, slot = created["id"], created["slots"][0]
        state.metadata["episode"] = eid
        try:
            if agent == "reference":
                await _play_reference(state, op, created, reference_model or "mock-idle")
            else:
                url = sandbox_mcp_url or os.environ.get("MDB_SANDBOX_MCP_URL", DEFAULT_SANDBOX_MCP_URL)
                mcp = MCPServerConfigHTTP(
                    type="http",
                    name="mindustry",
                    url=url,
                    headers={"Authorization": f"Bearer {slot['token']}"},
                )
                state = await as_solver(build_agent(agent, mcp, **(agent_options or {})))(state, generate)
        finally:
            final = await asyncio.to_thread(op.get, eid)
            if final.get("phase") not in ("finished", "recycled"):
                await asyncio.to_thread(op.abort, eid)
        return state

    return solve


async def _play_reference(
    state: TaskState, op: OperatorClient, created: dict[str, Any], model_id: str
) -> None:
    from harness.agent import TokenReporter, play
    from harness.providers import make_provider, resolve_model

    slot = created["slots"][0]
    run_dir = Path(created["run_dir"])
    reporter = TokenReporter(op.url, op.token, created["id"])
    res = await play(
        slot["mcp_url"],
        slot["token"],
        make_provider(resolve_model(model_id)),
        max_output_tokens=16384,
        reporter=reporter,
        log_path=run_dir / "harness.jsonl",
    )
    state.metadata["harness_stop"] = res.stop


# ---------------------------------------------------------------------------------------------- scorer


def episode_metrics(op: OperatorClient, episode_id: str) -> dict[str, Any]:
    """The episode's metrics.json content: from the operator API, else from the local run directory."""
    d = op.get(episode_id)
    if d.get("result"):
        return d["result"]
    f = Path(d.get("run_dir", "")) / "metrics.json"
    if f.is_file():
        return json.loads(f.read_text())
    raise RuntimeError(f"episode {episode_id} has no metrics yet (phase {d.get('phase')})")


@scorer(metrics=[mean(), stderr()])
def mdb_score():
    """Value = 1.0 when the episode passed, else 0.0; metadata carries the effort to pass, the raw diagnostic and efficiency metrics."""

    async def score(state: TaskState, target: Target) -> Score:
        eid = state.metadata.get("episode")
        if not eid:
            return Score(
                value=0.0, explanation="no episode was created", metadata={"harness_error": "no_episode"}
            )
        res = await asyncio.to_thread(episode_metrics, operator_from_env(), eid)
        sc = res["score"]
        passed = bool(res.get("passed"))
        return Score(
            value=1.0 if passed else 0.0,
            answer="passed" if passed else "not passed",
            explanation=f"{res['scenario']} seed {res['seed']}: {'passed' if passed else 'not passed'} (raw {sc['raw']}/{sc.get('target')}, {res['finish_reason']})",
            metadata={
                "episode": eid,
                "passed": passed,
                "tool_calls_to_pass": res.get("tool_calls_to_pass"),
                "turns_to_pass": res.get("turns_to_pass"),
                "ticks_to_pass": res.get("ticks_to_pass"),
                "raw": sc["raw"],
                "efficiency": res.get("efficiency"),
                "finish_reason": res.get("finish_reason"),
            },
        )

    return score


# ---------------------------------------------------------------------------------------------- tasks


def samples_for(entries: list[SetEntry], seeds: list[int]) -> list[Sample]:
    return [
        Sample(
            input=TASK_PROMPT,
            id=f"{e.scenario}#s{s}",
            metadata={"scenario": e.scenario, "seed": s, "overrides": e.overrides},
        )
        for e in entries
        for s in seeds
    ]


def make_task(
    entries: list[SetEntry],
    seeds: list[int],
    agent: str,
    *,
    name: str,
    reference_model: str | None = None,
    sandbox: Any = None,
    time_limit: int | None = 3 * 3600,
    agent_options: dict[str, Any] | None = None,
) -> Task:
    if agent not in AGENTS:
        raise ValueError(f"unknown agent '{agent}'; one of {', '.join(AGENTS)}")
    if sandbox is None and agent != "reference":
        sandbox = ("docker", COMPOSE_FILE)  # the egress-limited sandbox of docker/compose.yaml
    return Task(
        name=name,
        dataset=MemoryDataset(samples_for(entries, seeds), name=name),
        solver=mdb_episode(agent, reference_model=reference_model, agent_options=agent_options),
        scorer=mdb_score(),
        sandbox=sandbox,
        time_limit=time_limit,
        metadata={"benchmark": "mindustry-llm-benchmark", "agent": agent, "seeds": seeds},
    )


@task
def mdb_scenario(
    scenario: str = "survival/ground-zero-15",
    seeds: int | str = 5,
    agent: str = "claude_code",
    reference_model: str | None = None,
):
    """One scenario over ``seeds`` (N or a comma list)."""
    return make_task(
        [SetEntry(scenario)],
        parse_seeds(seeds),
        agent,
        name=scenario.replace("/", "-"),
        reference_model=reference_model,
    )


@task
def mdb_set(
    scenario_set: str = "core-v1",
    seeds: int | str = 5,
    agent: str = "claude_code",
    reference_model: str | None = None,
):
    """Every scenario of a set (``scenarios/sets/<name>.yaml``) over ``seeds``."""
    s = load_set(scenario_set)
    return make_task(list(s.entries), parse_seeds(seeds), agent, name=s.id, reference_model=reference_model)
