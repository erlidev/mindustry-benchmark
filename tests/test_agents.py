"""Check client configuration, argument handling, and credential forwarding."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.prompt import TASK_PROMPT
from mdb.cli import main


@pytest.mark.parametrize("agent", ["codex", "pi", "opencode"])
def test_play(agent, monkeypatch):
    monkeypatch.setenv("MDB_SLOT_TOKEN", "slot-secret")
    monkeypatch.setenv("MDB_OPERATOR_TOKEN", "operator-secret")
    directories = []

    def run(argv, *, cwd, env, check):
        directories.append(cwd)
        assert env["MDB_SLOT_TOKEN"] == "slot-secret"
        assert "MDB_OPERATOR_TOKEN" not in env
        assert "slot-secret" not in " ".join(argv)
        assert argv[-1] == TASK_PROMPT
        assert argv[argv.index("--model") + 1] == "provider/model"
        assert "--custom-setting" in argv
        if agent == "pi":
            config = json.loads((cwd / ".pi/mcp.json").read_text())
            assert config["mcpServers"]["mindustry"]["exposure"] == "direct"
            assert config["mcpServers"]["mindustry"]["url"] == "http://localhost:9999/mcp/v1"
        elif agent == "opencode":
            config = json.loads((cwd / "opencode.json").read_text())
            assert config["permission"] == {"*": "deny", "mindustry_*": "allow"}
            assert config["mcp"]["mindustry"]["oauth"] is False
        else:
            assert 'mcp_servers.mindustry.bearer_token_env_var="MDB_SLOT_TOKEN"' in argv
            assert 'mcp_servers.mindustry.default_tools_approval_mode="approve"' in argv
            assert argv[argv.index("--sandbox") + 1] == "read-only"
            assert "--dangerously-bypass-approvals-and-sandbox" not in argv
            assert not any(setting.startswith("apps._default.") for setting in argv)
            disabled = [argv[i + 1] for i, a in enumerate(argv) if a == "--disable"]
            assert disabled == ["computer_use", "browser_use", "browser_use_external", "apps"]
        return SimpleNamespace(returncode=7)

    monkeypatch.setattr("mdb.agents.subprocess.run", run)
    assert (
        main(
            [
                "play",
                agent,
                "--url",
                "http://localhost:9999/mcp/v1",
                "--model",
                "provider/model",
                "--",
                "--custom-setting",
                "value with spaces",
            ]
        )
        == 7
    )
    assert not Path(directories[0]).exists()


def test_play_missing_token(monkeypatch):
    monkeypatch.delenv("MDB_SLOT_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="Set MDB_SLOT_TOKEN"):
        main(["play", "codex"])


def test_play_missing_client(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr("mdb.agents.subprocess.run", missing)
    with pytest.raises(SystemExit, match="Install pi"):
        main(["play", "pi", "--token", "slot"])
