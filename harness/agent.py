"""The reference harness loop: an ordinary MCP client of ``/mcp/v1`` driving one slot through one provider adapter."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .context import NUDGE_TEXT, Context
from .prompt import SYSTEM_PROMPT
from .providers.base import Provider
from .types import Completion, ProviderFatal, ProviderRetryable, ToolResult, ToolSpec, Usage

log = logging.getLogger("harness")

MAX_NUDGES = 5  # consecutive responses without a tool call before the harness gives up on the episode
MAX_MODEL_CALLS = (
    20_000  # absolute guard; the scenario's tool-call budget normally ends the episode long before
)


@dataclass
class RetryPolicy:
    max_attempts: int = 10
    base_seconds: float = 2.0
    max_delay_seconds: float = 120.0


@dataclass
class HarnessResult:
    episode_finished: bool = False
    stop: str = ""  # finished | harness_stalled | provider_error | max_model_calls
    error: str | None = None
    model_calls: int = 0
    retries: int = 0
    turns: int = 0
    usage: Usage = field(default_factory=Usage)


class TokenReporter:
    """Posts per-turn output-token counts to the operator API (``POST /episodes/<id>/tokens``)."""

    def __init__(self, operator_url: str, operator_token: str, episode_id: str):
        self.url = f"{operator_url.rstrip('/')}/episodes/{episode_id}/tokens"
        self.http = httpx.AsyncClient(headers={"Authorization": f"Bearer {operator_token}"}, timeout=30)

    async def report(self, turn: int, usage: Usage, **extra: Any) -> None:
        body = {
            "turn": turn,
            "output_tokens": usage.output_tokens,
            "input_tokens": usage.input_tokens,
            **extra,
        }
        try:
            r = await self.http.post(self.url, json=body)
            if r.status_code >= 400:
                log.warning("token report rejected: %s %s", r.status_code, r.text[:200])
        except httpx.HTTPError as e:
            log.warning("token report failed: %s", e)

    async def close(self) -> None:
        await self.http.aclose()


class HarnessLog:
    """``harness.jsonl`` in the run directory: one line per model call, retry and harness decision."""

    def __init__(self, path: Path | None):
        self.f = open(path, "a", encoding="utf-8") if path else None  # noqa: SIM115

    def write(self, **row: Any) -> None:
        if self.f:
            self.f.write(
                json.dumps({"ts": round(time.time(), 3), **row}, separators=(",", ":"), default=str) + "\n"
            )
            self.f.flush()

    def close(self) -> None:
        if self.f:
            self.f.close()


def result_text(r: Any) -> str:
    parts = []
    for c in r.content:
        t = getattr(c, "type", "")
        if t == "text":
            parts.append(c.text)
        elif t == "image":
            parts.append("[image omitted by the reference harness]")
    return "\n".join(parts)


async def complete_with_retry(
    provider: Provider,
    system: str,
    tools: list[ToolSpec],
    messages: list[Any],
    max_tokens: int,
    policy: RetryPolicy,
    hlog: HarnessLog,
    sleep: Callable[[float], Awaitable[None]],
    stats: HarnessResult,
) -> Completion:
    """Provider errors are retried with exponential backoff; they never consume a game budget (the game is paused)."""
    for attempt in range(1, policy.max_attempts + 1):
        t0 = time.monotonic()
        try:
            comp = await asyncio.to_thread(provider.complete, system, tools, messages, max_tokens)
            comp_latency = time.monotonic() - t0
            hlog.write(
                event="model_call", attempt=attempt, latency=round(comp_latency, 2), stop=comp.stop_reason
            )
            return comp
        except ProviderRetryable as e:
            stats.retries += 1
            delay = min(policy.max_delay_seconds, policy.base_seconds * 2 ** (attempt - 1))
            hlog.write(event="provider_retry", attempt=attempt, delay=delay, error=str(e)[:300])
            log.warning(
                "provider error (attempt %d/%d), retrying in %.0fs: %s",
                attempt,
                policy.max_attempts,
                delay,
                e,
            )
            if attempt == policy.max_attempts:
                raise ProviderFatal(f"gave up after {attempt} attempts: {e}") from e
            await sleep(delay)
    raise AssertionError("unreachable")


async def play(
    url: str,
    token: str,
    provider: Provider,
    *,
    max_output_tokens: int,
    reporter: TokenReporter | None = None,
    log_path: Path | None = None,
    system_prompt: str = SYSTEM_PROMPT,
    retry: RetryPolicy | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    http_timeout: float = 600.0,
) -> HarnessResult:
    """Play one slot to the end of its episode. Never raises for game or provider trouble: see ``HarnessResult.stop``."""
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    retry = retry or RetryPolicy()
    hlog = HarnessLog(log_path)
    res = HarnessResult()
    http = httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {token}"}, timeout=httpx2.Timeout(http_timeout)
    )
    try:
        async with Client(streamable_http_client(url, http_client=http)) as client:
            tools = [
                ToolSpec(t.name, t.description or "", dict(t.input_schema))
                for t in (await client.list_tools()).tools
            ]
            briefing = result_text(await client.call_tool("get_briefing", {}))
            ctx = Context(briefing)
            turn_usage = Usage()
            nudges = 0
            while res.model_calls < MAX_MODEL_CALLS:
                try:
                    comp = await complete_with_retry(
                        provider,
                        system_prompt,
                        tools,
                        ctx.messages(),
                        max_output_tokens,
                        retry,
                        hlog,
                        sleep,
                        res,
                    )
                except ProviderFatal as e:
                    res.stop, res.error = "provider_error", str(e)
                    hlog.write(event="provider_error", error=str(e)[:500])
                    break
                res.model_calls += 1
                res.usage.add(comp.usage)
                turn_usage.add(comp.usage)
                hlog.write(
                    event="model_response",
                    turn=ctx.turn_index,
                    n=res.model_calls,
                    usage=vars(comp.usage),
                    text=comp.text[:2000],
                    reasoning=comp.reasoning[:2000],
                    calls=[{"name": c.name, "args": c.args} for c in comp.calls],
                    truncated=comp.truncated,
                    stop=comp.stop_reason,
                )
                if not comp.calls:
                    nudges += 1
                    if nudges > MAX_NUDGES:
                        res.stop = "harness_stalled"
                        res.error = f"{MAX_NUDGES} consecutive responses without a tool call"
                        hlog.write(event="stalled")
                        break
                    ctx.add_step(comp, [], turn_over=False, nudge=NUDGE_TEXT)
                    continue
                nudges = 0
                results: list[ToolResult] = []
                turn_over = False
                finished = False
                for c in comp.calls:
                    if "_invalid_json" in c.args:
                        results.append(
                            ToolResult(
                                c.id, c.name, "arguments were not valid JSON; send a JSON object", True
                            )
                        )
                        continue
                    r = await client.call_tool(c.name, c.args)
                    results.append(ToolResult(c.id, c.name, result_text(r), bool(r.is_error)))
                    sc = r.structured_content or {}
                    if c.name == "wait" and not r.is_error:
                        turn_over = True
                    if "finished" in sc or (
                        r.is_error and (sc.get("error") or {}).get("code") == "episode_finished"
                    ):
                        finished = True
                        break
                turn = ctx.turn_index
                ctx.add_step(comp, results, turn_over=turn_over or finished)
                if turn_over or finished:
                    res.turns = turn
                    if reporter:
                        await reporter.report(turn, turn_usage, model_calls=res.model_calls)
                    hlog.write(event="turn", turn=turn, usage=vars(turn_usage))
                    turn_usage = Usage()
                if finished:
                    res.episode_finished, res.stop = True, "finished"
                    break
            else:
                res.stop = "max_model_calls"
            if (
                turn_usage.output_tokens and reporter
            ):  # tokens of an unfinished turn (stalled / provider error)
                await reporter.report(ctx.turn_index, turn_usage, partial=True)
    finally:
        await http.aclose()
        hlog.write(
            event="end", stop=res.stop, error=res.error, model_calls=res.model_calls, retries=res.retries
        )
        hlog.close()
        if reporter:
            await reporter.close()
    return res
