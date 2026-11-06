"""Generic OpenAI-compatible chat-completions adapter (LM Studio, vLLM, llama.cpp server, OpenRouter, ...)."""

from __future__ import annotations

import json
import os
from typing import Any

import openai

from ..types import Completion, Msg, ProviderFatal, ProviderRetryable, ToolCall, ToolSpec, Usage


class OpenAIChatProvider:
    """Config::

    provider: openai-chat
    model: qwen3-30b-a3b
    base_url: http://127.0.0.1:1234/v1
    api_key_env: LMSTUDIO_API_KEY       # optional; local servers accept any key
    max_tokens_param: max_tokens        # or max_completion_tokens (OpenAI proper, reasoning models)
    reasoning: {reasoning_effort: medium}   # any keys here are sent in the request body as given
    """

    name = "openai-chat"

    def __init__(self, cfg: dict[str, Any], client: Any | None = None):
        self.model = cfg["model"]
        self.reasoning = dict(cfg.get("reasoning") or {})
        self.max_param = cfg.get("max_tokens_param", "max_tokens")
        self.client = client or openai.OpenAI(
            api_key=os.environ.get(cfg.get("api_key_env", ""), "") or "EMPTY",
            base_url=cfg.get("base_url"),
            max_retries=0,
            timeout=1800.0,
        )

    def complete(
        self, system: str, tools: list[ToolSpec], messages: list[Msg], max_output_tokens: int
    ) -> Completion:
        params: dict[str, Any] = {
            "model": self.model,
            "messages": to_chat_messages(system, messages),
            "tools": [
                {
                    "type": "function",
                    "function": {"name": t.name, "description": t.description, "parameters": t.schema},
                }
                for t in tools
            ],
            self.max_param: max_output_tokens,
        }
        if self.reasoning:
            params["extra_body"] = dict(self.reasoning)
        try:
            resp = self.client.chat.completions.create(**params)
        except openai.APIStatusError as e:
            if e.status_code in (408, 409, 429) or e.status_code >= 500:
                raise ProviderRetryable(f"{e.status_code}: {e.message}") from e
            raise ProviderFatal(f"{e.status_code}: {e.message}") from e
        except (openai.APIConnectionError, openai.APITimeoutError) as e:
            raise ProviderRetryable(f"{type(e).__name__}: {e}") from e
        return from_chat(resp)


def to_chat_messages(system: str, messages: list[Msg]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for m in messages:
        if m.role == "user":
            out.append({"role": "user", "content": m.text})
        elif m.role == "assistant":
            d: dict[str, Any] = {"role": "assistant", "content": m.text or None}
            if m.calls:
                d["tool_calls"] = [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {"name": c.name, "arguments": json.dumps(c.args, separators=(",", ":"))},
                    }
                    for c in m.calls
                ]
            elif not m.text:
                d["content"] = "(no output)"
            out.append(d)
        else:
            out.extend(
                {"role": "tool", "tool_call_id": r.call_id, "content": r.text or "(empty)"} for r in m.results
            )
    return out


def from_chat(resp: Any) -> Completion:
    ch = resp.choices[0]
    msg = ch.message
    calls = []
    for tc in msg.tool_calls or []:
        try:
            args = json.loads(tc.function.arguments or "{}")
        except json.JSONDecodeError:
            args = {"_invalid_json": tc.function.arguments}
        calls.append(ToolCall(tc.id, tc.function.name, args if isinstance(args, dict) else {"_value": args}))
    u = resp.usage
    det = getattr(u, "completion_tokens_details", None) if u else None
    reasoning = getattr(msg, "reasoning_content", None) or getattr(msg, "reasoning", None) or ""
    return Completion(
        text=msg.content or "",
        calls=calls,
        usage=Usage(
            output_tokens=getattr(u, "completion_tokens", 0) or 0,
            input_tokens=getattr(u, "prompt_tokens", 0) or 0,
            reasoning_tokens=getattr(det, "reasoning_tokens", None),
        ),
        stop_reason=str(ch.finish_reason),
        truncated=ch.finish_reason == "length",
        reasoning=reasoning if isinstance(reasoning, str) else "",
    )
