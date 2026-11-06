"""Provider adapters against a local fake HTTP server: checks the real SDK request bodies (thinking/effort/caching, store=false,
encrypted reasoning, max tokens) and the parsing of real wire formats, without network access or API keys."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from harness.providers.anthropic_ import AnthropicProvider
from harness.providers.openai_chat import OpenAIChatProvider
from harness.providers.openai_responses import OpenAIResponsesProvider
from harness.types import Msg, ProviderFatal, ProviderRetryable, ToolCall, ToolResult, ToolSpec

TOOLS = [
    ToolSpec("wait", "advance the game", {"type": "object", "properties": {"max_ticks": {"type": "integer"}}})
]
MSGS = [
    Msg("user", "brief"),
    Msg("assistant", "go", [ToolCall("t1", "wait", {"max_ticks": 30})]),
    Msg("tool", results=[ToolResult("t1", "wait", "digest")]),
]


def sse(events: list[tuple[str, dict]]) -> bytes:
    return "".join(f"event: {n}\ndata: {json.dumps(d)}\n\n" for n, d in events).encode()


ANTHROPIC_STREAM = sse(
    [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "model": "m",
                    "content": [],
                    "stop_reason": None,
                    "usage": {"input_tokens": 50, "output_tokens": 1},
                },
            },
        ),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "thinking", "thinking": ""},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "thinking_delta", "thinking": "plan it"},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "signature_delta", "signature": "SIG"},
            },
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {"type": "tool_use", "id": "toolu_1", "name": "wait", "input": {}},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": '{"max_ticks": 90}'},
            },
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 1}),
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                "usage": {"output_tokens": 321},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    ]
)

RESPONSES_BODY = {
    "id": "resp_1",
    "object": "response",
    "created_at": 1,
    "status": "completed",
    "model": "m",
    "parallel_tool_calls": True,
    "tool_choice": "auto",
    "tools": [],
    "output": [
        {
            "id": "rs_1",
            "type": "reasoning",
            "summary": [{"type": "summary_text", "text": "thinking about it"}],
            "encrypted_content": "ENC",
        },
        {
            "id": "fc_1",
            "type": "function_call",
            "call_id": "call_1",
            "name": "wait",
            "arguments": '{"max_ticks": 60}',
            "status": "completed",
        },
    ],
    "usage": {
        "input_tokens": 70,
        "output_tokens": 400,
        "total_tokens": 470,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens_details": {"reasoning_tokens": 350},
    },
}

CHAT_BODY = {
    "id": "c1",
    "object": "chat.completion",
    "created": 1,
    "model": "m",
    "choices": [
        {
            "index": 0,
            "finish_reason": "tool_calls",
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_9",
                        "type": "function",
                        "function": {"name": "wait", "arguments": '{"max_ticks": 30}'},
                    }
                ],
            },
        }
    ],
    "usage": {"prompt_tokens": 20, "completion_tokens": 55, "total_tokens": 75},
}


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")


@pytest.fixture()
def server():
    seen: list[dict] = []
    state = {"status": 200, "reply": None, "ctype": "application/json"}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append({"path": self.path, "body": body, "headers": dict(self.headers)})
            self.send_response(state["status"])
            self.send_header("Content-Type", state["ctype"])
            data = (
                state["reply"]
                if isinstance(state["reply"], bytes)
                else json.dumps(state["reply"] or {"error": {"message": "x", "type": "e"}}).encode()
            )
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", seen, state
    srv.shutdown()


def test_anthropic_request_and_stream_parsing(server):
    url, seen, state = server
    state.update(reply=ANTHROPIC_STREAM, ctype="text/event-stream")
    p = AnthropicProvider(
        {
            "model": "claude-x",
            "base_url": url,
            "reasoning": {"thinking": {"type": "adaptive", "display": "summarized"}, "effort": "medium"},
        },
    )
    c = p.complete("SYS", TOOLS, MSGS, 4096)
    body = seen[0]["body"]
    assert seen[0]["path"].endswith("/v1/messages") and body["stream"] is True
    assert body["max_tokens"] == 4096 and body["system"] == "SYS" and body["model"] == "claude-x"
    assert body["thinking"] == {"type": "adaptive", "display": "summarized"} and body["output_config"] == {
        "effort": "medium"
    }
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["tools"][0]["name"] == "wait" and body["tools"][0]["input_schema"]["type"] == "object"
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert not any(t.get("type", "").startswith(("web_", "code_")) for t in body["tools"])  # MCP tools only
    assert c.calls[0].args == {"max_ticks": 90} and c.usage.output_tokens == 321 and c.reasoning == "plan it"
    assert c.raw[0] == {"type": "thinking", "thinking": "plan it", "signature": "SIG"}


def test_anthropic_error_classes(server):
    url, _seen, state = server
    p = AnthropicProvider({"model": "m", "base_url": url})
    state["status"] = 529
    with pytest.raises(ProviderRetryable):
        p.complete("s", TOOLS, MSGS, 100)
    state["status"] = 400
    with pytest.raises(ProviderFatal):
        p.complete("s", TOOLS, MSGS, 100)


def test_openai_responses_request_and_parsing(server):
    url, seen, state = server
    state.update(reply=RESPONSES_BODY)
    p = OpenAIResponsesProvider(
        {"model": "gpt-x", "base_url": url, "reasoning": {"effort": "medium", "summary": "auto"}}
    )
    c = p.complete("SYS", TOOLS, MSGS, 2048)
    body = seen[0]["body"]
    assert seen[0]["path"].endswith("/responses")
    assert body["store"] is False and body["max_output_tokens"] == 2048 and body["instructions"] == "SYS"
    assert body["reasoning"] == {"effort": "medium", "summary": "auto"} and body["include"] == [
        "reasoning.encrypted_content"
    ]
    assert body["tools"][0] == {
        "type": "function",
        "name": "wait",
        "description": "advance the game",
        "parameters": TOOLS[0].schema,
        "strict": False,
    }
    assert body["input"][-1] == {"type": "function_call_output", "call_id": "t1", "output": "digest"}
    assert c.calls[0].id == "call_1" and c.usage.output_tokens == 400 and c.usage.reasoning_tokens == 350
    # the reasoning item with its encrypted content is replayed within the turn
    again = p.complete(
        "SYS",
        TOOLS,
        [
            *MSGS,
            Msg("assistant", calls=c.calls, raw=c.raw),
            Msg("tool", results=[ToolResult("call_1", "wait", "ok")]),
        ],
        2048,
    )
    assert any(
        i.get("type") == "reasoning" and i.get("encrypted_content") == "ENC" for i in seen[1]["body"]["input"]
    )
    assert again.calls


def test_openai_chat_request_and_parsing(server):
    url, seen, state = server
    state.update(reply=CHAT_BODY)
    p = OpenAIChatProvider(
        {
            "model": "local",
            "base_url": url,
            "reasoning": {"reasoning_effort": "low"},
            "max_tokens_param": "max_tokens",
        }
    )
    c = p.complete("SYS", TOOLS, MSGS, 777)
    body = seen[0]["body"]
    assert (
        seen[0]["path"].endswith("/chat/completions")
        and body["max_tokens"] == 777
        and body["reasoning_effort"] == "low"
    )
    assert (
        body["messages"][0] == {"role": "system", "content": "SYS"}
        and body["tools"][0]["function"]["name"] == "wait"
    )
    assert body["messages"][-1] == {"role": "tool", "tool_call_id": "t1", "content": "digest"}
    assert c.calls[0].args == {"max_ticks": 30} and c.usage.output_tokens == 55
