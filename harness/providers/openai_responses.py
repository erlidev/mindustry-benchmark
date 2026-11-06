"""OpenAI Responses API adapter (stateless: ``store=false``, encrypted reasoning replayed within the turn)."""

from __future__ import annotations

import json
import os
from typing import Any

import openai

from ..types import Completion, Msg, ProviderFatal, ProviderRetryable, ToolCall, ToolSpec, Usage


class OpenAIResponsesProvider:
    """Config::

    provider: openai
    model: gpt-5.5
    reasoning: {effort: medium, summary: auto}
    base_url: null                    # optional (Azure / proxies)
    api_key_env: OPENAI_API_KEY
    """

    name = "openai"

    def __init__(self, cfg: dict[str, Any], client: Any | None = None):
        self.model = cfg["model"]
        self.reasoning = dict(cfg.get("reasoning") or {})
        self.client = client or openai.OpenAI(
            api_key=os.environ.get(cfg.get("api_key_env", "OPENAI_API_KEY")) or "missing-key",
            base_url=cfg.get("base_url"),
            max_retries=0,
            timeout=900.0,
        )

    def complete(
        self, system: str, tools: list[ToolSpec], messages: list[Msg], max_output_tokens: int
    ) -> Completion:
        params: dict[str, Any] = {
            "model": self.model,
            "instructions": system,
            "input": to_responses_input(messages),
            "tools": [
                {
                    "type": "function",
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.schema,
                    "strict": False,
                }
                for t in tools
            ],
            "max_output_tokens": max_output_tokens,
            "store": False,
            "parallel_tool_calls": True,
        }
        if self.reasoning:
            params["reasoning"] = self.reasoning
            params["include"] = ["reasoning.encrypted_content"]
        try:
            resp = self.client.responses.create(**params)
        except openai.APIStatusError as e:
            if e.status_code in (408, 409, 429) or e.status_code >= 500:
                raise ProviderRetryable(f"{e.status_code}: {e.message}") from e
            raise ProviderFatal(f"{e.status_code}: {e.message}") from e
        except (openai.APIConnectionError, openai.APITimeoutError) as e:
            raise ProviderRetryable(f"{type(e).__name__}: {e}") from e
        return from_responses(resp)


def to_responses_input(messages: list[Msg]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "user":
            items.append({"role": "user", "content": m.text})
        elif m.role == "assistant":
            if m.raw:
                items.extend(m.raw)
                continue
            if m.text.strip():
                items.append({"role": "assistant", "content": m.text})
            for c in m.calls:
                items.append(
                    {
                        "type": "function_call",
                        "call_id": c.id,
                        "name": c.name,
                        "arguments": json.dumps(c.args, separators=(",", ":")),
                    }
                )
        else:
            for r in m.results:
                items.append(
                    {"type": "function_call_output", "call_id": r.call_id, "output": r.text or "(empty)"}
                )
    return items


def from_responses(resp: Any) -> Completion:
    text, calls, raw, reasoning = [], [], [], []
    for it in resp.output:
        d = it.model_dump(exclude_none=True)
        if it.type == "message":
            for part in it.content:
                if getattr(part, "type", "") == "output_text":
                    text.append(part.text)
        elif it.type == "function_call":
            try:
                args = json.loads(it.arguments or "{}")
            except json.JSONDecodeError:
                args = {"_invalid_json": it.arguments}
            calls.append(ToolCall(it.call_id, it.name, args if isinstance(args, dict) else {"_value": args}))
        elif it.type == "reasoning":
            for s in getattr(it, "summary", None) or []:
                reasoning.append(getattr(s, "text", ""))
        raw.append(d)
    u = resp.usage
    det = getattr(u, "output_tokens_details", None)
    cached = getattr(getattr(u, "input_tokens_details", None), "cached_tokens", None)
    incomplete = getattr(resp, "status", "") == "incomplete"
    reason = getattr(getattr(resp, "incomplete_details", None), "reason", None) if incomplete else None
    return Completion(
        text="\n".join(text),
        calls=calls,
        usage=Usage(
            output_tokens=u.output_tokens,
            input_tokens=u.input_tokens,
            reasoning_tokens=getattr(det, "reasoning_tokens", None),
            cached_tokens=cached,
        ),
        stop_reason=str(reason or getattr(resp, "status", "")),
        truncated=reason == "max_output_tokens",
        reasoning="\n".join(x for x in reasoning if x),
        raw=raw,
    )
