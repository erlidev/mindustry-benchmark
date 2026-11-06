#!/usr/bin/env python3
"""Smoke test of the benchmark image (docker/Dockerfile, target service).

    docker build -f docker/Dockerfile -t mdb .          # or --build-arg ENGINE_FROM=engine-local after build-engine.sh
    uv run python docker/smoke_test.py --image mdb [--cpus 2]

Starts the container with a mounted private pack, creates an episode through the operator API, connects over MCP with the
official client SDK, calls get_briefing, server_info and wait, and checks that the game content hash equals the pin in
the image's reference manifest, that a private-pack scenario is playable, and that the worker pool defaults to the CPU
cores of the container. Exit 0 only if everything holds. Needs only docker, httpx and the mcp SDK (the project's uv env).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

REPO = Path(__file__).resolve().parent.parent
PRIVATE_ID = "survival/smoke-private"


def sh(*cmd: str) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()


def host_port(name: str, container_port: int) -> int:
    return int(sh("docker", "port", name, f"{container_port}/tcp").splitlines()[0].rsplit(":", 1)[1])


def make_private_pack(root: Path) -> None:
    """A one-scenario private pack (same layout as scenarios/): the public ground-zero scenario under a private id."""
    src = (REPO / "scenarios" / "survival" / "ground-zero-15.yaml").read_text()
    out = root / "survival" / "smoke-private.yaml"
    out.parent.mkdir(parents=True)
    out.write_text(
        src.replace("id: survival/ground-zero-15", f"id: {PRIVATE_ID}").replace("pack: dev", "pack: private")
    )


async def play(mcp_url: str, token: str) -> dict:
    http = httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=httpx.Timeout(120))
    async with Client(streamable_http_client(mcp_url, http_client=http)) as c:
        brief = await c.call_tool("get_briefing", {})
        info = await c.call_tool("server_info", {})
        waited = await c.call_tool("wait", {"max_ticks": 120})
        shot = await c.call_tool(
            "screenshot", {}
        )  # the render worker: engine sprites, atlas and shaders from the image
    assert any(getattr(x, "type", "") == "image" for x in shot.content), "screenshot returned no image"
    for name, r in (("get_briefing", brief), ("server_info", info), ("wait", waited), ("screenshot", shot)):
        assert not r.is_error, f"{name}: {r.structured_content}"
    return {
        "briefing": brief.structured_content,
        "info": info.structured_content,
        "wait": waited.structured_content,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default="mdb")
    ap.add_argument(
        "--cpus", type=int, default=2, help="docker --cpus; the pool must default to this many episodes"
    )
    ap.add_argument("--keep", action="store_true", help="leave the container running")
    args = ap.parse_args()
    name = f"mdb-smoke-{uuid.uuid4().hex[:8]}"
    token = "smoke-" + uuid.uuid4().hex
    ok = False
    with tempfile.TemporaryDirectory() as tmp:
        priv = Path(tmp) / "private"
        make_private_pack(priv)
        sh(
            "docker", "run", "-d", "--name", name, "--cpus", str(args.cpus), "--memory", "2g",
            "-p", "127.0.0.1::8750", "-p", "127.0.0.1::8751",
            "-e", f"MDB_OPERATOR_TOKEN={token}",
            "-v", f"{priv}:/private:ro", "-e", "MDB_PRIVATE_SCENARIOS=/private",
            args.image,
        )  # fmt: skip
        try:
            mcp_port, op_port = host_port(name, 8750), host_port(name, 8751)
            op = httpx.Client(
                base_url=f"http://127.0.0.1:{op_port}/operator/v1",
                headers={"Authorization": f"Bearer {token}"},
                timeout=120,
            )
            for _ in range(60):
                try:
                    op.get("/episodes").raise_for_status()
                    break
                except httpx.HTTPError:
                    time.sleep(1)
            else:
                raise SystemExit("service did not come up:\n" + sh("docker", "logs", name))
            logs = sh("docker", "logs", name)
            assert f"episode pool        {args.cpus} " in logs, (
                f"pool should default to {args.cpus} cores:\n{logs}"
            )
            pin = json.loads(sh("docker", "exec", name, "cat", "/app/reference/manifest.json"))[
                "engine_content_hash"
            ]
            for scenario, pack in (("survival/ground-zero-15", "dev"), (PRIVATE_ID, "private")):
                ep = op.post("/episodes", json={"scenario": scenario, "seed": 0}).json()
                assert ep.get("slots"), ep
                slot = ep["slots"][0]
                out = asyncio.run(play(f"http://127.0.0.1:{mcp_port}/mcp/v1", slot["token"]))
                info = out["info"]
                assert info["content_hash"] == pin, (info["content_hash"], pin)
                assert info["engine"]["version"] == "160.7" and info["engine"]["pinned_commit"].startswith(
                    "17012d61"
                )
                assert info["scenario_pack"]["pack"] == pack, info["scenario_pack"]
                print(
                    f"ok {scenario} ({pack} pack): briefing {len(json.dumps(out['briefing']))} bytes, "
                    f"content hash {pin[:12]}.. matches the pin, wait -> {json.dumps(out['wait'])[:60]}, screenshot ok"
                )
                op.post(f"/episodes/{ep['id']}/abort")
            ok = True
        finally:
            if not ok:
                print(sh("docker", "logs", name), file=sys.stderr)
            if not args.keep:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    print("SMOKE OK" if ok else "SMOKE FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
