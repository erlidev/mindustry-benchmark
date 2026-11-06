"""Shared types of the game API service: errors with stable codes and tool results."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class ApiError(Exception):
    """A tool error with a stable ``code`` (see ``api_manual('errors')``) and a message that says how to fix it."""

    def __init__(self, code: str, msg: str, **extra: Any):
        super().__init__(f"{code}: {msg}")
        self.code = code
        self.msg = msg
        self.extra = extra

    def to_json(self) -> dict[str, Any]:
        return {"code": self.code, "msg": self.msg, **self.extra}


@dataclass
class ToolResult:
    """What a tool returns: ``data`` (becomes structuredContent), ``text`` (terse rendering), optional PNG image."""

    data: dict[str, Any]
    text: str
    image_png: bytes | None = None
    is_error: bool = False
    meta: dict[str, Any] = field(default_factory=dict)


def cap_text(s: str, n: int = 500) -> str:
    """Cap untrusted text at ``n`` characters."""
    return s if len(s) <= n else s[: n - 1] + "…"


def cap_untrusted(o: Any, n: int = 500) -> Any:
    """Recursively cap every ``untrusted_text`` value (string or mapping of strings) at ``n`` characters."""
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if k == "untrusted_text":
                if isinstance(v, str):
                    out[k] = cap_text(v, n)
                elif isinstance(v, dict):
                    out[k] = {kk: cap_text(vv, n) if isinstance(vv, str) else vv for kk, vv in v.items()}
                else:
                    out[k] = v
            else:
                out[k] = cap_untrusted(v, n)
        return out
    if isinstance(o, list):
        return [cap_untrusted(x, n) for x in o]
    return o


# Blocks whose configuration is free text written by a player or a map maker (prompt-injection surface, spec "Fairness").
TEXT_CONFIG_BLOCKS = frozenset({"message"})


def mark_text_config(o: Any) -> Any:
    """Move the free-text config (``cfg``) of message blocks into an ``untrusted_text`` field, in place, recursively.
    Tool results then carry map-maker and opponent text only under that name, where it is capped at 500 characters."""
    if isinstance(o, dict):
        if o.get("block") in TEXT_CONFIG_BLOCKS and isinstance(o.get("cfg"), str):
            o["untrusted_text"] = o.pop("cfg")
        for v in o.values():
            mark_text_config(v)
    elif isinstance(o, list):
        for v in o:
            mark_text_config(v)
    return o
