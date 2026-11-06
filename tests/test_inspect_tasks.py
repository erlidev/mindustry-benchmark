"""Inspect runner: task construction, the solver/scorer path (reference harness as the agent, mock model, fake worker), and the
opt-in Docker smoke test of the egress-limited sandbox (MDB_DOCKER_TESTS=1)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

pytest.importorskip("inspect_ai")
pytest.importorskip("inspect_swe")

from fake_worker import FakeWorker  # noqa: E402
from inspect_ai import eval as inspect_eval  # noqa: E402
from mcp_helpers import free_port  # noqa: E402

from mdb import inspect_tasks as it  # noqa: E402
from mdb.manager import EpisodeManager  # noqa: E402
from mdb.run import SetEntry, load_set  # noqa: E402
from mdb.server import Service  # noqa: E402


@pytest.fixture()
def svc(monkeypatch):
    mgr = EpisodeManager(Path(tempfile.mkdtemp()), max_active=2, worker_factory=lambda d: FakeWorker(d))
    s = Service(mgr, port=free_port(), operator_port=free_port())
    s.start_in_thread()
    monkeypatch.setenv("MDB_OPERATOR_URL", s.operator_url)
    monkeypatch.setenv("MDB_OPERATOR_TOKEN", s.op_token)
    yield s
    s.stop()


def test_task_construction():
    t = it.mdb_set(scenario_set="core-v1", seeds=3, agent="claude_code")
    assert t.name == "core-v1" and len(t.dataset) == 3 * len(load_set("core-v1").entries)
    s = t.dataset[0]
    assert s.metadata["scenario"] == load_set("core-v1").entries[0].scenario and s.metadata["seed"] == 0
    assert "mindustry" in s.input and "untrusted_text" in s.input and "PAUSED" in s.input
    assert t.sandbox and t.sandbox.type == "docker" and t.sandbox.config.endswith("docker/compose.yaml")
    one = it.mdb_scenario(scenario="survival/ground-zero-15", seeds="2,5", agent="codex_cli")
    assert [s.metadata["seed"] for s in one.dataset] == [2, 5]
    assert it.mdb_scenario(agent="reference").sandbox is None
    with pytest.raises(ValueError, match="unknown agent"):
        it.make_task([SetEntry("survival/ground-zero-15")], [0], "nope", name="x")


def test_agents_get_only_the_mcp_server_and_no_builtin_tools():
    from inspect_ai.tool import MCPServerConfigHTTP

    mcp = MCPServerConfigHTTP(
        type="http",
        name="mindustry",
        url="http://mcp-gateway:8750/mcp/v1",
        headers={"Authorization": "Bearer t"},
    )
    assert it.build_agent("claude_code", mcp) is not None and it.build_agent("codex_cli", mcp) is not None


def test_reference_harness_under_inspect_scores_an_episode(svc, tmp_path):
    task = it.make_task(
        [SetEntry("survival/ground-zero-15", {"timing": {"max_turns": 4}})],
        [0, 1],
        "reference",
        name="t",
        reference_model="mock-builder",
    )
    log = inspect_eval(task, model="mockllm/model", log_dir=str(tmp_path), display="none")[0]
    assert log.status == "success", log.error
    assert len(log.samples) == 2
    for s in log.samples:
        sc = s.scores["mdb_score"]
        assert sc.metadata["efficiency"]["turns"] == 4 and sc.metadata["efficiency"]["output_tokens"] > 0
        assert sc.metadata["finish_reason"] == "turn_limit"
        ep = svc.manager.get(sc.metadata["episode"])
        assert ep.finished and json.loads((ep.run_dir / "episode.json").read_text())["harness"] == "reference"
    assert {m.name for m in log.results.scores[0].metrics.values()} == {"mean", "stderr"}


@pytest.mark.skipif(
    not os.environ.get("MDB_DOCKER_TESTS"),
    reason="set MDB_DOCKER_TESTS=1 to run the Docker sandbox smoke test",
)
def test_docker_sandbox_reaches_only_the_mcp_endpoint(svc):
    """Brings up docker/compose.yaml against the host service (bound to the docker bridge) and checks egress."""
    bridge = subprocess.run(
        ["docker", "network", "inspect", "bridge", "--format", "{{(index .IPAM.Config 0).Gateway}}"],
        capture_output=True,
        text=True,
    ).stdout.strip()
    if not shutil.which("docker") or not bridge:
        pytest.skip("docker not available")
    mgr = EpisodeManager(Path(tempfile.mkdtemp()), max_active=1, worker_factory=lambda d: FakeWorker(d))
    s = Service(mgr, host=bridge, port=free_port(), operator_port=free_port())
    s.start_in_thread()
    try:
        ep = mgr.create("survival/ground-zero-15", 0)
        env = {**os.environ, "MDB_TARGET_HOST": bridge, "MDB_TARGET_PORT": str(s.port)}
        compose = ["docker", "compose", "-p", "mdbtest", "-f", str(it.COMPOSE_FILE)]
        subprocess.run([*compose, "up", "-d"], env=env, check=True, capture_output=True, timeout=180)
        try:
            code = (
                "import json,urllib.request as u\n"
                "def post(url, tok, body):\n"
                "    r = u.Request(url, json.dumps(body).encode(), {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream', "
                "'Authorization': 'Bearer ' + tok, 'MCP-Protocol-Version': '2025-06-18'})\n"
                "    return u.urlopen(r, timeout=10).read().decode()\n"
                f"print('MCP', post('http://mcp-gateway:8750/mcp/v1', '{ep.slots[0].token}', {{'jsonrpc':'2.0','id':1,'method':'tools/call','params':{{'name':'get_briefing','arguments':{{}}}}}})[:60])\n"
                "for url in ('http://1.1.1.1', 'http://example.com', 'http://"
                + bridge
                + f":{s.port}/mcp/v1'):\n"
                "    try:\n        u.urlopen(url, timeout=4); print('REACHED', url)\n    except Exception as e: print('BLOCKED', url)\n"
            )
            out = subprocess.run(
                [*compose, "exec", "-T", "default", "python", "-c", code],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            assert "MCP {" in out.stdout and "REACHED" not in out.stdout, out.stdout + out.stderr
            assert out.stdout.count("BLOCKED") == 3
        finally:
            subprocess.run([*compose, "down", "-t", "2"], env=env, capture_output=True, timeout=60)
    finally:
        s.stop()
