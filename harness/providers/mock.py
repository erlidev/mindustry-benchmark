"""Scripted provider for tests and smoke runs: no network, deterministic, reports plausible token counts."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from ..types import Completion, Msg, ProviderFatal, ProviderRetryable, ToolCall, ToolSpec, Usage

# (messages, call_index) -> list of (tool, args); the provider turns it into a Completion
Policy = Callable[[list[Msg], int], list[tuple[str, dict[str, Any]]] | str]


def idle_policy(messages: list[Msg], n: int) -> list[tuple[str, dict[str, Any]]]:
    """The idle agent: only ``wait``."""
    return [("wait", {"max_ticks": 3600})]


def builder_policy(messages: list[Msg], n: int) -> list[tuple[str, dict[str, Any]]]:
    """A tiny ground-zero opener (drill + conveyor into the core), then waits. Exercises build/notes/status calls."""
    script: list[list[tuple[str, dict[str, Any]]]] = [
        [
            (
                "notes_write",
                {"text": "plan: mechanical drills on copper south of the core, conveyor x=129 into the core"},
            )
        ],
        [
            (
                "build",
                {
                    "plans": [
                        {"block": "mechanical-drill", "x": 127, "y": 44, "rotation": 0},
                        {"block": "mechanical-drill", "x": 130, "y": 44, "rotation": 0},
                    ]
                },
            ),
            ("build_line", {"block": "conveyor", "from": {"x": 129, "y": 44}, "to": {"x": 129, "y": 49}}),
        ],
        [("get_status", {})],
    ]
    if n < len(script):
        return script[n]
    return (
        [("wait", {"max_ticks": 600})] if n % 2 == 0 else [("get_status", {}), ("wait", {"max_ticks": 600})]
    )


POLICIES: dict[str, Policy] = {"idle": idle_policy, "builder": builder_policy}


class MockProvider:
    """``policy`` decides the tool calls from the messages; ``fail_first`` raises retryable errors first (retry tests)."""

    name = "mock"

    def __init__(self, policy: Policy | str = "idle", *, fail_first: int = 0, fatal: bool = False):
        self.policy = POLICIES[policy] if isinstance(policy, str) else policy
        self.fail_first = fail_first
        self.fatal = fatal
        self.n = 0
        self.attempts = 0
        self.requests: list[tuple[str, list[ToolSpec], list[Msg], int]] = []

    def complete(
        self, system: str, tools: list[ToolSpec], messages: list[Msg], max_output_tokens: int
    ) -> Completion:
        self.attempts += 1
        if self.fatal:
            raise ProviderFatal("mock: fatal")
        if self.attempts <= self.fail_first:
            raise ProviderRetryable("mock: 429 rate limited")
        self.requests.append((system, tools, messages, max_output_tokens))
        out = self.policy(messages, self.n)
        self.n += 1
        if isinstance(out, str):
            return Completion(
                text=out,
                usage=Usage(output_tokens=max(1, len(out) // 4), input_tokens=100),
                stop_reason="end_turn",
            )
        calls = [ToolCall(f"mock_{self.n}_{i}", name, args) for i, (name, args) in enumerate(out)]
        n_out = 12 + sum(len(json.dumps(a)) // 4 + 6 for _, a in out)
        return Completion(
            text="",
            calls=calls,
            usage=Usage(output_tokens=n_out, input_tokens=200 + 50 * len(messages)),
            stop_reason="tool_use",
        )
