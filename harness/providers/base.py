"""Provider adapter interface. Adapters are thin: they translate neutral messages to one API and back, nothing else."""

from __future__ import annotations

from typing import Any, Protocol

from ..types import Completion, Msg, ToolSpec


class Provider(Protocol):
    name: str

    def complete(
        self, system: str, tools: list[ToolSpec], messages: list[Msg], max_output_tokens: int
    ) -> Completion:
        """One blocking model call. Raises ProviderRetryable (rate limit, overload, timeout, connection) or
        ProviderFatal (everything else)."""
        ...


def merge_user_blocks(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge consecutive messages of the same role whose content is a block list (Anthropic-style)."""
    out: list[dict[str, Any]] = []
    for m in msgs:
        if out and out[-1]["role"] == m["role"]:
            out[-1]["content"] = list(out[-1]["content"]) + list(m["content"])
        else:
            out.append({"role": m["role"], "content": list(m["content"])})
    return out
