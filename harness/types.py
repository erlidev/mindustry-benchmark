"""Provider-neutral message types shared by the context builder and the provider adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class ToolResult:
    call_id: str
    name: str
    text: str
    is_error: bool = False


@dataclass
class Usage:
    output_tokens: int = 0  # includes reasoning/thinking tokens (what the provider bills as output)
    input_tokens: int = 0
    reasoning_tokens: int | None = None
    cached_tokens: int | None = None

    def add(self, other: Usage) -> None:
        self.output_tokens += other.output_tokens
        self.input_tokens += other.input_tokens
        for k in ("reasoning_tokens", "cached_tokens"):
            if getattr(other, k) is not None:
                setattr(self, k, (getattr(self, k) or 0) + getattr(other, k))


@dataclass
class Completion:
    """One model response."""

    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    stop_reason: str = ""  # provider's word, e.g. end_turn / tool_use / max_tokens / length
    truncated: bool = False  # hit the output-token cap
    reasoning: str = ""  # provider-reported reasoning summary, logged only (never fed back as text)
    raw: Any = None  # opaque provider blob replayed with the in-progress turn (thinking blocks etc.)


@dataclass
class Msg:
    """role: user (text), assistant (text + calls, optional raw), tool (results)."""

    role: str
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    results: list[ToolResult] = field(default_factory=list)
    raw: Any = None


class ProviderRetryable(Exception):
    """Rate limit, overload, timeout or connection trouble: retried with backoff, never charged to a budget."""


class ProviderFatal(Exception):
    """Authentication, bad request, unknown model: retrying cannot help."""
