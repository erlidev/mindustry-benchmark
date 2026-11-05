"""MCP protocol policy: one fixed revision for every client by default, newer revisions only behind a toggle.

The MCP connection must not be a variable between harnesses (docs/STATUS.md "MCP protocol: standardized"). So by default
(``mode="pinned"``) the endpoint speaks exactly :data:`PINNED_VERSION` over stateless Streamable HTTP:

* ``initialize`` from a client that asks for a newer revision is answered with the pinned one (the lifecycle rule: the
  server replies with the revision it supports; a client that can speak it carries on).
* ``initialize`` from a client whose newest revision is older than the pinned one gets a JSON-RPC error that names the
  supported revision and the requested one.
* 2026-07-28 style requests (``server/discover``, the per-request ``_meta`` protocol-version envelope) get the
  ``-32022 unsupported protocol version`` error naming the pinned revision, which makes SDK clients fall back to the handshake.
* Any request whose ``MCP-Protocol-Version`` header names another revision gets HTTP 400 with the same error.

``mode="latest"`` removes the gate: the SDK negotiates whatever the client asks for (2024-11-05 .. 2025-11-25 via the
handshake, 2026-07-28 stateless) and the 2026-07-28 cache hints are advertised. Tool results are identical in both modes;
only the transport/protocol envelope differs. The gate also records the effective revision per slot for episode.json.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS, KNOWN_PROTOCOL_VERSIONS

PINNED_VERSION = "2025-06-18"
MODES = ("pinned", "latest")
DEFAULT_MODE = "pinned"
HEADER = "mcp-protocol-version"
META_KEY = "io.modelcontextprotocol/protocolVersion"
UNSUPPORTED = (
    -32022
)  # 2026-07-28 "unsupported protocol version"; -32602 is used for initialize (lifecycle spec example)
MAX_BODY = 4_000_000


def check_mode(mode: str) -> str:
    if mode not in MODES:
        raise ValueError(f"unknown MCP protocol mode '{mode}'; use one of: {', '.join(MODES)}")
    return mode


def describe(mode: str) -> dict[str, Any]:
    """What the server speaks in this mode (for server_info / episode.json)."""
    if mode == "pinned":
        return {"mode": "pinned", "revision": PINNED_VERSION, "supported": [PINNED_VERSION]}
    return {"mode": "latest", "supported": list(KNOWN_PROTOCOL_VERSIONS)}


def _older(a: str, b: str) -> bool:
    """True when ``a`` is a known revision older than ``b``."""
    return a in KNOWN_PROTOCOL_VERSIONS and KNOWN_PROTOCOL_VERSIONS.index(a) < KNOWN_PROTOCOL_VERSIONS.index(
        b
    )


def _rpc_error(msg_id: Any, code: int, message: str, data: dict[str, Any]) -> bytes:
    return json.dumps(
        {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message, "data": data}},
        separators=(",", ":"),
    ).encode()


def _is_modern(msg: dict[str, Any]) -> str | None:
    """The claimed 2026-07-28-style version when the request is a stateless-era one, else None."""
    if msg.get("method") == "server/discover":
        return (msg.get("params") or {}).get("protocolVersion") or KNOWN_PROTOCOL_VERSIONS[-1]
    meta = (msg.get("params") or {}).get("_meta")
    if msg.get("method") != "initialize" and isinstance(meta, dict) and META_KEY in meta:
        return str(meta[META_KEY])
    return None


class ProtocolGate:
    """ASGI middleware in front of the SDK app (behind the bearer gate); see the module docstring."""

    def __init__(
        self,
        app: Any,
        path: str,
        mode: str = DEFAULT_MODE,
        record: Callable[[str, str], None] | None = None,
    ):
        self.app, self.path, self.mode = app, path, check_mode(mode)
        self.record = record  # record(slot_token, effective_revision)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(self.path) or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        body = b""
        more = True
        while more:
            ev = await receive()
            if ev["type"] == "http.disconnect":
                return
            body += ev.get("body", b"")
            more = ev.get("more_body", False)
            if len(body) > MAX_BODY:
                break
        hdrs = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
        try:
            parsed = json.loads(body) if body else None
        except ValueError:
            parsed = None  # let the SDK produce its own parse error
        msgs = parsed if isinstance(parsed, list) else [parsed]
        new_body = body
        effective: str | None = None
        for i, msg in enumerate(msgs):
            if not isinstance(msg, dict):
                continue
            verdict = self._inspect(msg, hdrs)
            if isinstance(verdict, tuple):  # (status, body)
                await self._reply(send, *verdict)
                return
            if verdict is not None:
                effective = effective or verdict["effective"]
                if "rewrite" in verdict:
                    msgs[i] = verdict["rewrite"]
                    new_body = json.dumps(msgs if isinstance(parsed, list) else msgs[0]).encode()
        tok = (
            hdrs.get("authorization", "")[7:].strip()
            if hdrs.get("authorization", "").lower().startswith("bearer ")
            else ""
        )
        if effective and tok and self.record:
            self.record(tok, effective)

        sent = False

        async def replay() -> Any:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": new_body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    def _inspect(
        self, msg: dict[str, Any], hdrs: dict[str, str]
    ) -> tuple[int, bytes] | dict[str, Any] | None:
        mid = msg.get("id")
        method = msg.get("method")
        header = hdrs.get(HEADER)
        modern = _is_modern(msg)
        if self.mode == "latest":
            if method == "initialize":
                req = str((msg.get("params") or {}).get("protocolVersion"))
                return {
                    "effective": req
                    if req in HANDSHAKE_PROTOCOL_VERSIONS
                    else HANDSHAKE_PROTOCOL_VERSIONS[-1]
                }
            if modern:
                return {"effective": modern}
            return {"effective": header} if header in KNOWN_PROTOCOL_VERSIONS else None
        # ---- pinned
        pinned = PINNED_VERSION
        supported = {"supported": [pinned]}
        if modern is not None:
            return (
                400,
                _rpc_error(
                    mid,
                    UNSUPPORTED,
                    f"unsupported protocol version {modern}: this server speaks MCP {pinned} only (initialize handshake, "
                    "stateless Streamable HTTP). Send initialize with protocolVersion " + pinned + ".",
                    {**supported, "requested": modern},
                ),
            )
        if method == "initialize":
            params = msg.get("params") or {}
            req = params.get("protocolVersion")
            if isinstance(req, str) and _older(req, pinned):
                return (
                    200,
                    _rpc_error(
                        mid,
                        -32602,
                        f"Unsupported protocol version {req}: this benchmark server speaks MCP {pinned} only, which "
                        "your client does not offer. Use a client that supports MCP 2025-06-18 or newer.",
                        {**supported, "requested": req},
                    ),
                )
            out = dict(msg)
            out["params"] = {**params, "protocolVersion": pinned}  # the SDK answers with exactly this
            return {"effective": pinned, "rewrite": out}
        if header is not None and header != pinned:
            return (
                400,
                _rpc_error(
                    mid,
                    UNSUPPORTED,
                    f"unsupported MCP-Protocol-Version {header}: this server speaks {pinned} only. "
                    f"Re-run initialize and send MCP-Protocol-Version: {pinned}.",
                    {**supported, "requested": header},
                ),
            )
        return {"effective": pinned}

    @staticmethod
    async def _reply(send: Any, status: int, body: bytes) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
