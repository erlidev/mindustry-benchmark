"""Anthropic Messages API adapter (tool use; streaming so large output caps never hit HTTP timeouts)."""

from __future__ import annotations

from typing import Any

import anthropic

from ..types import Completion, Msg, ProviderFatal, ProviderRetryable, ToolCall, ToolSpec, Usage
from .base import merge_user_blocks


class AnthropicProvider:
    """Config (``harness/models.yaml``)::

    provider: anthropic
    model: claude-sonnet-5-5
    reasoning: {thinking: {type: adaptive, display: summarized}, effort: medium}
    cache: true                    # automatic prompt caching (billing only; never changes behaviour)
    """

    name = "anthropic"

    def __init__(self, cfg: dict[str, Any], client: Any | None = None):
        self.model = cfg["model"]
        self.reasoning = dict(cfg.get("reasoning") or {})
        self.cache = bool(cfg.get("cache", True))
        # the harness owns retries (backoff, logging); the SDK's own retry is turned off
        self.client = client or anthropic.Anthropic(
            max_retries=0, timeout=anthropic.Timeout(900.0, connect=10.0), **_client_kwargs(cfg)
        )

    def complete(
        self, system: str, tools: list[ToolSpec], messages: list[Msg], max_output_tokens: int
    ) -> Completion:
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_output_tokens,
            "system": system,
            "messages": to_anthropic_messages(messages),
            "tools": [
                {"name": t.name, "description": t.description, "input_schema": t.schema} for t in tools
            ],
        }
        if "thinking" in self.reasoning:
            params["thinking"] = self.reasoning["thinking"]
        if "effort" in self.reasoning:
            params["output_config"] = {"effort": self.reasoning["effort"]}
        if self.cache:
            params["cache_control"] = {"type": "ephemeral"}
        try:
            with self.client.messages.stream(**params) as stream:
                resp = stream.get_final_message()
        except anthropic.APIStatusError as e:
            if e.status_code in (408, 409, 429) or e.status_code >= 500:  # 529 = overloaded
                raise ProviderRetryable(f"{e.status_code}: {e.message}") from e
            raise ProviderFatal(f"{e.status_code}: {e.message}") from e
        except (anthropic.APIConnectionError, anthropic.APITimeoutError) as e:
            raise ProviderRetryable(f"{type(e).__name__}: {e}") from e
        except TypeError as e:  # the SDK raises this when no credentials resolve
            raise ProviderFatal(
                f"Anthropic credentials missing (set ANTHROPIC_API_KEY or run `ant auth login`): {e}"
            ) from e
        return from_anthropic(resp)


def _client_kwargs(cfg: dict[str, Any]) -> dict[str, Any]:
    kw: dict[str, Any] = {}
    if cfg.get("base_url"):
        kw["base_url"] = cfg["base_url"]
    return kw


def to_anthropic_messages(messages: list[Msg]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "user":
            out.append({"role": "user", "content": [{"type": "text", "text": m.text}]})
        elif m.role == "assistant":
            if m.raw:
                blocks = list(m.raw)
            else:
                blocks = [{"type": "text", "text": m.text}] if m.text.strip() else []
                blocks += [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.args} for c in m.calls]
            out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "(no output)"}]})
        else:
            out.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": r.call_id,
                            "content": r.text or "(empty)",
                            **({"is_error": True} if r.is_error else {}),
                        }
                        for r in m.results
                    ],
                }
            )
    return merge_user_blocks(out)


def from_anthropic(resp: Any) -> Completion:
    text, calls, raw, reasoning = [], [], [], []
    for b in resp.content:
        if b.type == "text":
            text.append(b.text)
            raw.append({"type": "text", "text": b.text})
        elif b.type == "tool_use":
            calls.append(ToolCall(b.id, b.name, dict(b.input or {})))
            raw.append({"type": "tool_use", "id": b.id, "name": b.name, "input": dict(b.input or {})})
        elif b.type == "thinking":
            reasoning.append(b.thinking or "")
            raw.append({"type": "thinking", "thinking": b.thinking, "signature": b.signature})
        elif b.type == "redacted_thinking":
            raw.append({"type": "redacted_thinking", "data": b.data})
    u = resp.usage
    return Completion(
        text="\n".join(text),
        calls=calls,
        usage=Usage(
            output_tokens=u.output_tokens,
            input_tokens=(u.input_tokens or 0)
            + (getattr(u, "cache_read_input_tokens", 0) or 0)
            + (getattr(u, "cache_creation_input_tokens", 0) or 0),
            cached_tokens=getattr(u, "cache_read_input_tokens", None),
        ),
        stop_reason=str(resp.stop_reason),
        truncated=resp.stop_reason == "max_tokens",
        reasoning="\n".join(x for x in reasoning if x),
        raw=raw,
    )
