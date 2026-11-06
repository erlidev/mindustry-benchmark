"""Local CLI agents for self-reported play-tests (spec: Self-run, any harness)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

from harness.prompt import TASK_PROMPT

AGENTS = ("codex", "pi", "opencode")
CODEX_DISABLED_FEATURES = ("computer_use", "browser_use", "browser_use_external", "apps")


def command(kind: str, url: str, model: str | None, extra: list[str], work: Path) -> list[str]:
    """Write temporary connection settings and return an argv list. No shell is used."""
    if kind == "codex":
        argv = [
            "codex",
            "exec",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "-c",
            f"mcp_servers.mindustry.url={json.dumps(url)}",
            "-c",
            'mcp_servers.mindustry.bearer_token_env_var="MDB_SLOT_TOKEN"',
            # `exec` cannot prompt for MCP approval. Approve only the episode server.
            "-c",
            'mcp_servers.mindustry.default_tools_approval_mode="approve"',
            "-c",
            'web_search="disabled"',
            # Codex otherwise loads the user's own computer-use and browser tools into the session; the agent gets only the episode.
            *[arg for feature in CODEX_DISABLED_FEATURES for arg in ("--disable", feature)],
        ]
    elif kind == "pi":
        config = work / ".pi" / "mcp.json"
        config.parent.mkdir()
        config.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "mindustry": {
                            "url": url,
                            "headers": {"Authorization": "Bearer ${MDB_SLOT_TOKEN}"},
                            "exposure": "direct",
                        }
                    }
                }
            )
        )
        argv = [
            "pi",
            "--print",
            "--approve",
            "--no-builtin-tools",
            "--no-context-files",
            "--tools",
            "mcp__mindustry__*",
        ]
    elif kind == "opencode":
        config = work / "opencode.json"
        config.write_text(
            json.dumps(
                {
                    "$schema": "https://opencode.ai/config.json",
                    "mcp": {
                        "mindustry": {
                            "type": "remote",
                            "url": url,
                            "oauth": False,
                            "headers": {"Authorization": "Bearer {env:MDB_SLOT_TOKEN}"},
                        }
                    },
                    "permission": {"*": "deny", "mindustry_*": "allow"},
                }
            )
        )
        argv = ["opencode", "run"]
    else:
        raise ValueError(f"unknown agent: {kind}")
    if model:
        argv += ["--model", model]
    return [*argv, *extra, TASK_PROMPT]


def cmd_play(args: argparse.Namespace) -> int:
    token = args.token or os.environ.get("MDB_SLOT_TOKEN")
    if not token:
        raise SystemExit("Set MDB_SLOT_TOKEN or pass --token with the episode slot token.")
    extra = args.agent_args
    if extra[:1] == ["--"]:
        extra = extra[1:]
    env = {**os.environ, "MDB_SLOT_TOKEN": token}
    # Local agents receive no operator credential from this command.
    env.pop("MDB_OPERATOR_TOKEN", None)
    with tempfile.TemporaryDirectory(prefix="mdb-play-") as directory:
        work = Path(directory)
        argv = command(args.agent, args.url, args.model, extra, work)
        try:
            return subprocess.run(argv, cwd=work, env=env, check=False).returncode
        except FileNotFoundError:
            raise SystemExit(f"Install {args.agent} and add it to PATH before you run mdb play.") from None
