"""Native external-tool runs retain images and reject unrelated execution."""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from pydantic import ValidationError

from agentbridge.external_tools import AgentRunRequest, Executor, forward_tool, run_agent
from agentbridge.tracing import RequestTrace


def request():
    return AgentRunRequest(
        model="codex/gpt-6.1-sol",
        instructions="Inspect the image and return JSON.",
        input="Transcript",
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "screenshots",
                    "parameters": {"type": "object"},
                },
            }
        ],
        tool_executor={"url": "http://127.0.0.1:9000/tools", "token": "test-token"},
        output_schema={"type": "object"},
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/tools",
        "http://localhost:9000/tools",
        "http://127.0.0.1/tools",
        "http://user:password@127.0.0.1:9000/tools",
    ],
)
def test_external_executor_is_explicit_loopback_only(url):
    with pytest.raises(ValidationError):
        Executor(url=url, token="secret")


async def test_forwarding_preserves_inline_images_and_callback_auth():
    result = {
        "success": True,
        "contentItems": [
            {"type": "inputText", "text": '{"image_id":"f1"}'},
            {"type": "inputImage", "imageUrl": "data:image/png;base64,YQ=="},
        ],
    }

    def callback(incoming):
        assert incoming.headers["Authorization"] == "Bearer test-token"
        assert json.loads(incoming.content)["arguments"] == {"timestamps": [12]}
        return httpx.Response(200, json=result)

    async with httpx.AsyncClient(transport=httpx.MockTransport(callback)) as client:
        assert (
            await forward_tool(
                client,
                request(),
                {
                    "tool": "screenshots",
                    "callId": "c1",
                    "arguments": {"timestamps": [12]},
                },
                "r1",
            )
            == result
        )
        with pytest.raises(RuntimeError, match="outside"):
            await forward_tool(
                client,
                request(),
                {
                    "tool": "shell",
                    "callId": "c2",
                    "arguments": {},
                },
                "r1",
            )


class FakeStdin:
    def __init__(self):
        self.messages = []

    def write(self, data):
        self.messages.append(json.loads(data))

    async def drain(self):
        pass


class FakeProcess:
    pid = 1234
    returncode = 0

    def __init__(self, events):
        self.stdin = FakeStdin()
        self.stdout = asyncio.StreamReader()
        self.stderr = asyncio.StreamReader()
        for event in events:
            self.stdout.feed_data((json.dumps(event) + "\n").encode())
        self.stdout.feed_eof()
        self.stderr.feed_eof()


def events():
    return [
        {"id": 1, "result": {}},
        {"id": 2, "result": {"config": {"mcp_servers": {}}}},
        {"id": 3, "result": {"thread": {"id": "t1"}}},
        {"id": 4, "result": {"turn": {"id": "u1"}}},
        {
            "id": 99,
            "method": "item/tool/call",
            "params": {
                "threadId": "t1",
                "turnId": "u1",
                "callId": "c1",
                "tool": "screenshots",
                "arguments": {"timestamps": [12]},
            },
        },
        {
            "method": "item/completed",
            "params": {
                "item": {
                    "type": "agentMessage",
                    "phase": "final_answer",
                    "text": '{"markdown":"done"}',
                }
            },
        },
        {"method": "turn/completed", "params": {"turn": {"id": "u1", "status": "completed"}}},
    ]


async def test_single_thread_turn_with_native_image_tool_response():
    process = FakeProcess(events())
    trace = RequestTrace("invoke_agent", "agentrun-test", "codex", request().model)
    result = {
        "success": True,
        "contentItems": [
            {"type": "inputImage", "imageUrl": "data:image/png;base64,YQ=="},
        ],
    }
    with (
        patch("asyncio.create_subprocess_exec", AsyncMock(return_value=process)),
        patch(
            "agentbridge.external_tools.forward_tool",
            AsyncMock(return_value=result),
        ),
    ):
        response = await run_agent(request(), "/codex", trace)
    messages = process.stdin.messages
    assert [m["method"] for m in messages if "method" in m] == [
        "initialize",
        "initialized",
        "config/read",
        "thread/start",
        "turn/start",
    ]
    assert messages[3]["params"]["dynamicTools"][0]["name"] == "screenshots"
    assert messages[4]["params"]["effort"] == "high"
    assert messages[5] == {"id": 99, "result": result}
    assert response["output"] == {"markdown": "done"}
    assert response["tool_calls"][0]["image_count"] == 1
    stages = trace.snapshot()["entries"]
    assert [event["stage"] for event in stages] == [
        "received", "codex_start", "provider", "tool_callback",
    ]
    assert stages[-1]["outcome"] == "completed"


async def test_foreign_turn_and_builtin_execution_are_rejected():
    for change in ("foreign_turn", "builtin"):
        sequence = events()
        if change == "foreign_turn":
            sequence[4]["params"]["turnId"] = "other"
        else:
            sequence[4] = {
                "method": "item/completed",
                "params": {
                    "item": {"type": "commandExecution"},
                },
            }
        process = FakeProcess(sequence)
        with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=process)):
            with pytest.raises(RuntimeError):
                await run_agent(request(), "/codex")


@pytest.mark.parametrize("server", [{}, {"enabled": True}])
async def test_inherited_mcp_is_refused_before_thread_creation(server):
    sequence = events()
    sequence[1]["result"]["config"]["mcp_servers"] = {"unreviewed": server}
    process = FakeProcess(sequence)
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=process)):
        with pytest.raises(RuntimeError, match="inherited enabled MCP"):
            await run_agent(request(), "/codex")
    assert not any(m.get("method") == "thread/start" for m in process.stdin.messages)


async def test_configured_mcp_disabled_at_launch_and_in_thread(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    original = '[mcp_servers."odd.name"]\ncommand="/usr/bin/true"\n'
    config = tmp_path / "config.toml"
    config.write_text(original)
    sequence = events()
    sequence[1]["result"]["config"]["mcp_servers"] = {"odd.name": {"enabled": False}}
    # This test does not need a callback; preserve the synthetic final response.
    sequence.pop(4)
    process = FakeProcess(sequence)
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=process)) as spawn:
        await run_agent(request(), "/codex")
    assert ("-c", 'mcp_servers={"odd.name"={enabled=false}}') in list(
        zip(spawn.await_args.args, spawn.await_args.args[1:])
    )
    thread = next(m for m in process.stdin.messages if m.get("method") == "thread/start")
    assert thread["params"]["config"]["mcp_servers"] == {"odd.name": {"enabled": False}}
    assert config.read_text() == original


@pytest.mark.parametrize("change", ["undeclared", "namespaced", "native_started", "unknown"])
async def test_only_request_tools_can_reach_the_executor(change):
    sequence = events()
    if change in {"undeclared", "namespaced"}:
        sequence[4]["params"]["tool"] = "shell" if change == "undeclared" else "screenshots"
        if change == "namespaced":
            sequence[4]["params"]["namespace"] = "global_mcp"
    else:
        sequence[4] = {
            "method": "item/started",
            "params": {
                "item": {"type": "commandExecution" if change == "native_started" else "newTool"}
            },
        }
    process = FakeProcess(sequence)
    with (
        patch("asyncio.create_subprocess_exec", AsyncMock(return_value=process)),
        patch("agentbridge.external_tools.forward_tool", AsyncMock()) as forward,
    ):
        with pytest.raises(RuntimeError, match="outside"):
            await run_agent(request(), "/codex")
    forward.assert_not_awaited()
