"""Fixtures and helpers for tests that drive the real MCP endpoint against a real worker JVM."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from mdb.manager import EpisodeManager
from mdb.server import Service
from mdb.worker_client import worker_built

needs_worker = [
    pytest.mark.worker,
    pytest.mark.skipif(not worker_built(), reason="engine/worker not built; run engine/scripts/bootstrap.sh"),
]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def service(tmp_path_factory):
    mgr = EpisodeManager(tmp_path_factory.mktemp("runs"), max_active=2)
    svc = Service(mgr, port=free_port(), operator_port=free_port())
    svc.start_in_thread()
    yield svc
    svc.stop()


@pytest.fixture
def episode(service):
    ep = service.manager.create("survival/ground-zero-15", 3)
    yield ep
    ep.abort()


def with_client(svc: Service, token: str, fn: Callable[[Client], Awaitable[Any]]) -> Any:
    async def run() -> Any:
        http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=httpx2.Timeout(120))
        async with Client(streamable_http_client(svc.agent_url, http_client=http)) as client:
            return await fn(client)

    return asyncio.run(run())


def text_of(result: Any) -> str:
    return "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text")
