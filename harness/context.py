"""Context policy of the reference harness, fixed for every model (spec: "Reference harness behaviour").

What the model sees on every request:

1. the system prompt (``prompt.py``),
2. the briefing (the ``get_briefing`` result) and, once there are older turns, one block listing the agent's *own tool
   calls* of those turns (results, replies and reasoning dropped),
3. the last ``FULL_TURNS`` (8) turns in full: the agent's text, tool calls and their results,
4. the current status digest and the slot's notes. Both ride on the latest ``wait`` result (the server includes the
   notes in every digest), which is always inside the full window, so nothing extra is fetched or charged.

A *turn* is the run of model responses up to and including the one whose tool calls contain a successful ``wait``.
Provider-private blobs (thinking blocks, encrypted reasoning) are replayed only for the turn in progress; completed
turns are rebuilt from the neutral text and calls.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .types import Completion, Msg, ToolCall, ToolResult

FULL_TURNS = 8
ARGS_CAP = 600  # characters of one older call's arguments in the "earlier turns" block

BEGIN_TEXT = "The game is paused at tick 0. Begin."
NUDGE_TEXT = "You did not call a tool. Act through tool calls: queue what you want, then call `wait` to advance the game."


@dataclass
class Step:
    """One model response and the results of its tool calls."""

    text: str
    calls: list[ToolCall]
    results: list[ToolResult]
    raw: object = None
    nudge: str = ""  # harness message appended when the response had no tool call


@dataclass
class Turn:
    index: int
    steps: list[Step] = field(default_factory=list)


def render_call(c: ToolCall) -> str:
    args = json.dumps(c.args, separators=(",", ":"), ensure_ascii=False) if c.args else ""
    if len(args) > ARGS_CAP:
        args = args[: ARGS_CAP - 1] + "…"
    return f"{c.name}({args})"


def summarize_older(turns: list[Turn]) -> str:
    lines = [f"T{t.index}: " + "; ".join(render_call(c) for s in t.steps for c in s.calls) for t in turns]
    return "Earlier turns, only your own tool calls (their results are dropped):\n" + "\n".join(lines)


class Context:
    def __init__(self, briefing: str, full_turns: int = FULL_TURNS):
        self.briefing = briefing
        self.full_turns = full_turns
        self.done: list[Turn] = []
        self.cur = Turn(index=1)

    @property
    def turn_index(self) -> int:
        return self.cur.index

    def add_step(
        self, comp: Completion, results: list[ToolResult], *, turn_over: bool, nudge: str = ""
    ) -> None:
        self.cur.steps.append(Step(comp.text, list(comp.calls), results, raw=comp.raw, nudge=nudge))
        if turn_over:
            self.done.append(self.cur)
            self.cur = Turn(index=self.cur.index + 1)

    def messages(self) -> list[Msg]:
        older = self.done[: -self.full_turns] if len(self.done) > self.full_turns else []
        full = self.done[len(older) :] + [self.cur]
        head = f"BRIEFING\n{self.briefing}"
        if older:
            head += "\n\n" + summarize_older(older)
        head += "\n\n" + BEGIN_TEXT if not self.done and not self.cur.steps else ""
        msgs = [Msg("user", head)]
        for t in full:
            in_progress = t is self.cur
            for s in t.steps:
                msgs.append(Msg("assistant", s.text, s.calls, raw=s.raw if in_progress else None))
                if s.results:
                    msgs.append(Msg("tool", results=s.results))
                if s.nudge:
                    msgs.append(Msg("user", s.nudge))
        return msgs
