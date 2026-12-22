"""
Unit tests for server functions and endpoint handlers.

These tests mock the Claude SDK and test server logic in isolation.

Usage:
- pytest tests/test_server.py -v
"""

import base64
import json
import os
import signal
import sys
from importlib.metadata import version
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import pyvips
from fastapi.testclient import TestClient

from agentbridge import __version__
from agentbridge.models import (
    ChatCompletionRequest,
    FunctionDefinition,
    ImageUrl,
    ImageUrlContent,
    Message,
    TextContent,
    Tool,
    resolve_model_request,
)
from agentbridge.server import (
    ClaudeResponse,
    SessionLogger,
    _build_codex_command,
    _call_codex_image,
    _cleanup_codex_generated_thread,
    _codex_output_schema,
    _message_from_openrouter,
    _openrouter_client_kwargs,
    _openrouter_payload,
    _openrouter_to_dict,
    _parse_codex_json_lines,
    _parse_codex_run,
    _print_banner,
    _read_codex_generated_image,
    _resolve_codex_reasoning_effort,
    _stream_error_event,
    _usage_from_openrouter,
    _watch_parent_process,
    app,
    build_tool_prompt,
    dashboard_state,
    extract_text_from_content,
    format_messages,
    format_multimodal_messages,
    main,
    parse_tool_response,
)


def test_stream_error_event_uses_openai_error_shape():
    """Streaming failures are machine-readable instead of assistant text."""
    event = _stream_error_event(
        "Provider request failed.",
        error_type="server_error",
        code="provider_error",
    )

    assert event.startswith("data: ")
    payload = json.loads(event.removeprefix("data: ").strip())
    assert payload == {
        "error": {
            "message": "Provider request failed.",
            "type": "server_error",
            "param": None,
            "code": "provider_error",
        }
    }


def _png_bytes() -> bytes:
    return pyvips.Image.black(8, 10, bands=3).invert().pngsave_buffer()


@pytest.mark.parametrize("kind", ["png", "jpeg", "webp"])
def test_raster_validation(kind, monkeypatch):
    from agentbridge import server

    raw = pyvips.Image.black(9, 7, bands=3).write_to_buffer("." + kind)
    validate = server._validate_raster_bytes
    assert validate(raw, max_bytes=len(raw)) == ("image/" + kind, 9, 7)
    with pytest.raises(ValueError, match="media type"):
        validate(raw, max_bytes=len(raw), expected_media_type="image/gif")
    with pytest.raises(ValueError, match="size limit"):
        validate(raw, max_bytes=len(raw) - 1)
    with pytest.raises(ValueError):
        validate(raw[:14], max_bytes=len(raw))
    monkeypatch.setattr(server, "MAX_IMAGE_PIXELS", 62)
    with pytest.raises(ValueError, match="pixel limit"):
        validate(raw, max_bytes=len(raw))


@pytest.mark.parametrize("raw", [b"<svg/>", b"%PDF-1.6", b"GIF89a", b"RIFF1234WAVE"])
def test_raster_rejects_other_formats(raw):
    from agentbridge.server import _validate_raster_bytes

    with pytest.raises(ValueError, match="Unsupported"):
        _validate_raster_bytes(raw, max_bytes=100)


class TestFormatMessages:
    """Tests for format_messages function."""

    def test_single_user_message(self):
        """Single user message formats correctly."""
        messages = [Message(role="user", content="Hello")]
        result = format_messages(messages)
        assert "User: Hello" in result

    def test_single_system_message(self):
        """System message appears at start."""
        messages = [
            Message(role="system", content="Be helpful"),
            Message(role="user", content="Hello"),
        ]
        result = format_messages(messages)
        assert result.startswith("System: Be helpful")
        assert "User: Hello" in result

    def test_conversation_format(self):
        """Multi-turn conversation formats correctly."""
        messages = [
            Message(role="user", content="Hi"),
            Message(role="assistant", content="Hello!"),
            Message(role="user", content="How are you?"),
        ]
        result = format_messages(messages)
        assert "User: Hi" in result
        assert "Assistant: Hello!" in result
        assert "User: How are you?" in result

    def test_empty_assistant_message_skipped(self):
        """Empty assistant messages are skipped."""
        messages = [
            Message(role="user", content="Hi"),
            Message(role="assistant", content=""),
            Message(role="user", content="Hello?"),
        ]
        result = format_messages(messages)
        # Should not have "Assistant:" for empty message
        assert result.count("Assistant:") == 0

    def test_none_content_handled(self):
        """None content (for tool calls) handled gracefully."""
        messages = [
            Message(role="assistant", content=None),
            Message(role="user", content="Continue"),
        ]
        result = format_messages(messages)
        # Should not crash, assistant line might be empty
        assert "User: Continue" in result


class TestExtractTextContent:
    """Tests for extract_text_from_content used by server formatting functions."""

    def test_single_text_part(self):
        """Single text part extracted."""
        content = [TextContent(type="text", text="Hello world")]
        result = extract_text_from_content(content)
        assert result == "Hello world"

    def test_multiple_text_parts(self):
        """Multiple text parts joined with space."""
        content = [
            TextContent(type="text", text="Hello"),
            TextContent(type="text", text="World"),
        ]
        result = extract_text_from_content(content)
        assert result == "Hello World"

    def test_mixed_content_text_and_image(self):
        """Mixed content extracts text and image placeholders."""
        content = [
            TextContent(type="text", text="Look at this:"),
            ImageUrlContent(
                type="image_url",
                image_url=ImageUrl(url="data:image/png;base64,abc"),
            ),
        ]
        result = extract_text_from_content(content)
        assert "Look at this:" in result
        assert "[image: base64 data]" in result

    def test_empty_content_list(self):
        """Empty content list returns empty string."""
        result = extract_text_from_content([])
        assert result == ""


class TestBuildToolPrompt:
    """Tests for build_tool_prompt function."""

    def test_single_tool_prompt(self):
        """Single tool creates appropriate prompt."""
        tools = [
            Tool(
                type="function",
                function=FunctionDefinition(
                    name="get_weather",
                    description="Get weather",
                    parameters={"type": "object", "properties": {"city": {"type": "string"}}},
                ),
            )
        ]
        result = build_tool_prompt(tools)
        assert "JSON object" in result
        assert '"type": "object"' in result

    def test_multiple_tools_prompt(self):
        """Multiple tools creates choice prompt."""
        tools = [
            Tool(
                type="function",
                function=FunctionDefinition(name="tool1"),
            ),
            Tool(
                type="function",
                function=FunctionDefinition(name="tool2"),
            ),
        ]
        result = build_tool_prompt(tools)
        assert "tool1" in result
        assert "tool2" in result
        assert "function" in result.lower()

    def test_tool_prompt_contains_schema(self):
        """Tool prompt includes function schema."""
        tools = [
            Tool(
                type="function",
                function=FunctionDefinition(
                    name="calculate",
                    parameters={
                        "type": "object",
                        "properties": {
                            "operation": {"type": "string"},
                            "numbers": {"type": "array"},
                        },
                    },
                ),
            )
        ]
        result = build_tool_prompt(tools)
        assert "operation" in result
        assert "numbers" in result


class TestParseToolResponse:
    """Tests for parse_tool_response function."""

    def test_parse_json_block(self):
        """Parse JSON in code block."""
        text = '```json\n{"city": "NYC"}\n```'
        tools = [
            Tool(
                type="function",
                function=FunctionDefinition(name="get_weather"),
            )
        ]
        remaining, tool_calls = parse_tool_response(text, tools)
        assert remaining == ""
        assert len(tool_calls) == 1
        assert tool_calls[0].function.name == "get_weather"
        args = json.loads(tool_calls[0].function.arguments)
        assert args["city"] == "NYC"

    def test_parse_raw_json(self):
        """Parse raw JSON object."""
        text = '{"value": 42}'
        tools = [
            Tool(
                type="function",
                function=FunctionDefinition(name="process"),
            )
        ]
        remaining, tool_calls = parse_tool_response(text, tools)
        assert len(tool_calls) == 1
        args = json.loads(tool_calls[0].function.arguments)
        assert args["value"] == 42

    def test_parse_multi_tool_response(self):
        """Parse response with function name for multiple tools."""
        text = '{"function": "tool2", "arguments": {"x": 1}}'
        tools = [
            Tool(type="function", function=FunctionDefinition(name="tool1")),
            Tool(type="function", function=FunctionDefinition(name="tool2")),
        ]
        remaining, tool_calls = parse_tool_response(text, tools)
        assert len(tool_calls) == 1
        assert tool_calls[0].function.name == "tool2"

    def test_undeclared_tool_name_is_rejected(self):
        tools = [
            Tool(type="function", function=FunctionDefinition(name="get_weather")),
            Tool(type="function", function=FunctionDefinition(name="get_time")),
        ]
        with pytest.raises(RuntimeError, match="outside this call's definitions"):
            parse_tool_response('{"function":"run_shell","arguments":{}}', tools)

    def test_empty_tool_list_never_returns_tool_calls(self):
        text = '{"function":"run_shell","arguments":{}}'
        assert parse_tool_response(text, []) == (text, [])

    def test_no_json_returns_original_text(self):
        """No JSON returns original text."""
        text = "This is just plain text with no JSON."
        tools = [
            Tool(type="function", function=FunctionDefinition(name="test")),
        ]
        remaining, tool_calls = parse_tool_response(text, tools)
        assert remaining == text
        assert len(tool_calls) == 0

    def test_invalid_json_returns_text(self):
        """Invalid JSON returns original text."""
        text = "{invalid json here}"
        tools = [
            Tool(type="function", function=FunctionDefinition(name="test")),
        ]
        remaining, tool_calls = parse_tool_response(text, tools)
        # Should return original text since JSON is invalid
        assert remaining == text or len(tool_calls) == 0

    def test_tool_call_has_id(self):
        """Tool calls have unique IDs."""
        text = '{"key": "value"}'
        tools = [
            Tool(type="function", function=FunctionDefinition(name="test")),
        ]
        _, tool_calls = parse_tool_response(text, tools)
        assert tool_calls[0].id.startswith("call_")


class TestClaudeResponse:
    """Tests for ClaudeResponse container class."""

    def test_empty_response(self):
        """Empty response defaults."""
        resp = ClaudeResponse()
        assert resp.text == ""
        assert resp.tool_calls == []
        assert resp.usage is None
        assert not resp.has_tool_calls
        assert resp.finish_reason == "stop"

    def test_response_with_text(self):
        """Response with text."""
        resp = ClaudeResponse()
        resp.text = "Hello world"
        assert resp.text == "Hello world"
        assert resp.finish_reason == "stop"

    def test_response_with_tool_calls(self):
        """Response with tool calls."""
        from agentbridge.models import FunctionCall, ToolCall

        resp = ClaudeResponse()
        resp.tool_calls = [
            ToolCall(
                id="call_123",
                function=FunctionCall(name="test", arguments="{}"),
            )
        ]
        assert resp.has_tool_calls
        assert resp.finish_reason == "tool_calls"

    def test_get_usage_with_data(self):
        """get_usage returns OpenAI-format usage."""
        resp = ClaudeResponse()
        resp.usage = {"input_tokens": 100, "output_tokens": 50}
        usage = resp.get_usage()
        assert usage["prompt_tokens"] == 100
        assert usage["completion_tokens"] == 50
        assert usage["total_tokens"] == 150

    def test_get_usage_without_data(self):
        """get_usage returns zeros when no data."""
        resp = ClaudeResponse()
        usage = resp.get_usage()
        assert usage["prompt_tokens"] == 0
        assert usage["completion_tokens"] == 0
        assert usage["total_tokens"] == 0

    def test_get_usage_partial_data(self):
        """get_usage handles partial data."""
        resp = ClaudeResponse()
        resp.usage = {"input_tokens": 50}  # Missing output_tokens
        usage = resp.get_usage()
        assert usage["prompt_tokens"] == 50
        assert usage["completion_tokens"] == 0
        assert usage["total_tokens"] == 50


class TestCodexHelpers:
    """Tests for Codex CLI helper functions."""

    def test_build_codex_command_puts_global_options_before_exec(self):
        """Codex global approval policy must appear before the exec subcommand."""
        with patch("agentbridge.server._codex_binary", return_value="/bin/codex"):
            cmd = _build_codex_command(
                "gpt-5.4-mini",
                Path("/tmp/work"),
                Path("/tmp/work/out.txt"),
                [Path("/tmp/work/image.png")],
                "high",
            )

        assert cmd[:3] == ["/bin/codex", "-a", "never"]
        assert cmd.index("-a") < cmd.index("exec")
        assert cmd[-1] == "-"
        model_arg_index = cmd.index("-m")
        assert cmd[model_arg_index + 1] == "gpt-5.4-mini"
        assert ("-c", 'model_reasoning_effort="high"') in list(zip(cmd, cmd[1:]))
        image_arg_index = cmd.index("--image")
        assert cmd[image_arg_index + 1] == "/tmp/work/image.png"

    @pytest.mark.parametrize("strict", [False, True])
    def test_chat_command_excludes_inherited_and_builtin_tools(self, strict):
        """Ordinary text requests must receive the same tool isolation as strict requests."""
        with patch("agentbridge.server._codex_binary", return_value="/bin/codex"):
            cmd = _build_codex_command(
                "gpt-6.1-sol", Path("/tmp/work"), Path("/tmp/work/out.txt"), [], strict=strict
            )

        pairs = list(zip(cmd, cmd[1:]))
        for feature in (
            "shell_tool",
            "unified_exec",
            "apps",
            "plugins",
            "multi_agent",
            "browser_use",
            "computer_use",
            "code_mode",
            "image_generation",
        ):
            assert ("--disable", feature) in pairs
        assert ("-c", 'web_search="disabled"') in pairs
        assert ("-c", "mcp_servers={}") in pairs
        assert cmd.count("--ignore-user-config") == 1
        assert ("--sandbox", "read-only") in pairs
        assert "--enable" not in cmd

    def test_strict_image_command_isolates_config_and_enables_only_image_profile(self):
        with patch("agentbridge.server._codex_binary", return_value="/bin/codex"):
            cmd = _build_codex_command(
                "gpt-5.6-sol",
                Path("/tmp/work"),
                Path("/tmp/work/out.txt"),
                [Path("/tmp/work/reference.png")],
                "high",
                output_schema=Path("/tmp/work/schema.json"),
                strict=True,
                image_generation=True,
            )

        exec_index = cmd.index("exec")
        assert cmd.index("--disable") < exec_index
        assert cmd[exec_index + 1 : exec_index + 5] == [
            "--json",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
        ]
        assert ["--disable", "shell_tool"] == cmd[3:5]
        assert "unified_exec" in cmd[:exec_index]
        assert "image_generation" in cmd[:exec_index]
        assert ("--enable", "image_generation") in list(zip(cmd, cmd[1:]))
        assert ("--disable", "plugins") in list(zip(cmd, cmd[1:]))
        assert cmd[cmd.index("--output-schema") + 1] == "/tmp/work/schema.json"

    @pytest.mark.parametrize(
        ("model", "expected"),
        [
            ("gpt-6.1-sol", "high"),
            ("gpt-6-astra", "low"),
            ("gpt-5.6-sol", "high"),
            ("gpt-5.4-mini", "high"),
        ],
    )
    async def test_image_generation_uses_model_reasoning_default(self, model, expected):
        generated = _png_bytes()
        proc = AsyncMock()
        proc.returncode = 0
        proc.communicate.return_value = (b"", b"")
        with (
            patch("agentbridge.server._codex_binary", return_value="/bin/codex"),
            patch("agentbridge.server.asyncio.create_subprocess_exec", return_value=proc) as spawn,
            patch("agentbridge.server._read_codex_generated_image", return_value=generated),
        ):
            image, usage = await _call_codex_image(
                model=f"codex/{model}",
                prompt="Clean this page",
                media_type="image/png",
                source_data=_png_bytes(),
                request_id="test-image-reasoning",
            )

        assert image == generated
        assert usage is None
        assert spawn.await_args.args[spawn.await_args.args.index("-m") + 1] == model
        assert f'model_reasoning_effort="{expected}"' in spawn.await_args.args

    def test_parse_codex_run_extracts_trusted_thread_and_disallowed_tool_types(self):
        thread_id = "019feb8d-47c8-78e2-ba97-2d62a15b71c0"
        output = "\n".join(
            [
                json.dumps({"type": "thread.started", "thread_id": thread_id}),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"type": "command_execution", "command": "pwd"},
                    }
                ),
            ]
        )

        parsed = _parse_codex_run(output)

        assert parsed.thread_id == thread_id
        assert parsed.unexpected_tool_types == ("command_execution",)

    @pytest.mark.parametrize("kind", ["mcp_tool_call", "function_call", "future_tool_call"])
    def test_all_chat_runs_reject_native_and_unknown_tools(self, kind):
        parsed = _parse_codex_run(json.dumps({"type": "item.started", "item": {"type": kind}}))
        assert parsed.unexpected_tool_types == (kind,)

    def test_image_generation_requires_an_explicit_image_request(self):
        output = json.dumps({"type": "item.completed", "item": {"type": "image_generation"}})
        assert _parse_codex_run(output).unexpected_tool_types == ("image_generation",)
        assert _parse_codex_run(output, image_generation=True).unexpected_tool_types == ()

    def test_codex_output_schema_extracts_openai_wrapper(self):
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
        assert (
            _codex_output_schema(
                {
                    "type": "json_schema",
                    "json_schema": {"name": "answer", "strict": True, "schema": schema},
                }
            )
            == schema
        )

    def test_generated_image_is_read_only_from_exact_thread_directory(self, tmp_path, monkeypatch):
        thread_id = "019feb8d-47c8-78e2-ba97-2d62a15b71c0"
        directory = tmp_path / "generated_images" / thread_id
        directory.mkdir(parents=True)
        expected = _png_bytes()
        (directory / "result.png").write_bytes(expected)
        monkeypatch.setenv("CODEX_HOME", str(tmp_path))

        assert _read_codex_generated_image(thread_id) == expected
        _cleanup_codex_generated_thread(thread_id)
        assert not directory.exists()

    def test_generated_image_size_is_checked_before_reading(self, tmp_path, monkeypatch):
        thread_id = "019feb8d-47c8-78e2-ba97-2d62a15b71c0"
        directory = tmp_path / "generated_images" / thread_id
        directory.mkdir(parents=True)
        (directory / "result.png").write_bytes(_png_bytes())
        monkeypatch.setenv("CODEX_HOME", str(tmp_path))

        with (
            patch("agentbridge.server.MAX_IMAGE_OUTPUT_BYTES", 4),
            pytest.raises(RuntimeError, match="size limit"),
        ):
            _read_codex_generated_image(thread_id)

    def test_parse_codex_json_lines_extracts_assistant_text_and_usage(self):
        """Codex JSONL parser handles assistant item and usage events."""
        output = "\n".join(
            [
                json.dumps({"type": "thread.started", "id": "abc"}),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {
                            "type": "assistant_message",
                            "content": [{"type": "text", "text": "hello"}],
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "turn.completed",
                        "usage": {"input_tokens": 3, "output_tokens": 2},
                    }
                ),
            ]
        )

        text, usage = _parse_codex_json_lines(output)
        assert text == "hello"
        assert usage == {"input_tokens": 3, "output_tokens": 2}

    def test_parse_codex_json_lines_extracts_agent_message_text(self):
        """Codex CLI agent_message events are treated as assistant output."""
        output = "\n".join(
            [
                json.dumps({"type": "thread.started", "thread_id": "abc"}),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {
                            "id": "item_0",
                            "type": "agent_message",
                            "text": "AGENTBRIDGE_CODEX_OK",
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "turn.completed",
                        "usage": {"input_tokens": 5, "output_tokens": 1},
                    }
                ),
            ]
        )

        text, usage = _parse_codex_json_lines(output)
        assert text == "AGENTBRIDGE_CODEX_OK"
        assert usage == {"input_tokens": 5, "output_tokens": 1}

    def test_gpt55_defaults_to_high_reasoning_effort(self):
        """gpt-5.5 Codex requests default to high reasoning."""
        request = ChatCompletionRequest(
            model="codex/gpt-5.5",
            messages=[Message(role="user", content="Hello")],
        )
        resolution = resolve_model_request(request.model)

        assert _resolve_codex_reasoning_effort(request, resolution) == "high"

    @pytest.mark.parametrize("model", ["gpt-6.1-sol", "gpt-5.6-sol"])
    def test_sol_defaults_to_high_reasoning_effort(self, model):
        """Sol Codex requests use their catalog reasoning default."""
        request = ChatCompletionRequest(
            model=f"codex/{model}",
            messages=[Message(role="user", content="Hello")],
        )
        resolution = resolve_model_request(request.model)

        assert _resolve_codex_reasoning_effort(request, resolution) == "high"

    @pytest.mark.parametrize("explicit_effort, expected", [(None, "low"), ("high", "high")])
    def test_astra_reasoning_effort(self, explicit_effort, expected):
        request = ChatCompletionRequest(
            model="codex/gpt-6-astra",
            messages=[Message(role="user", content="Hello")],
            reasoning_effort=explicit_effort,
        )
        resolution = resolve_model_request(request.model)

        assert _resolve_codex_reasoning_effort(request, resolution) == expected

    def test_request_reasoning_effort_overrides_gpt55_default(self):
        """Explicit reasoning_effort wins over the gpt-5.5 default."""
        request = ChatCompletionRequest(
            model="codex/gpt-5.5",
            messages=[Message(role="user", content="Hello")],
            reasoning_effort="medium",
        )
        resolution = resolve_model_request(request.model)

        assert _resolve_codex_reasoning_effort(request, resolution) == "medium"


class TestOpenRouterHelpers:
    """Tests for OpenRouter adapter helper functions."""

    def test_openrouter_client_kwargs_include_sdk_metadata(self, monkeypatch, tmp_path):
        """OpenRouter SDK client receives key and optional site metadata."""
        monkeypatch.setenv("AGENTBRIDGE_CONFIG_DIR", str(tmp_path))
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
        monkeypatch.setenv("OPENROUTER_SITE_URL", "https://agentbridge.test")
        monkeypatch.setenv("OPENROUTER_APP_NAME", "AgentBridge Test")

        kwargs = _openrouter_client_kwargs()

        assert kwargs == {
            "api_key": "sk-or-test",
            "timeout_ms": 120000,
            "http_referer": "https://agentbridge.test",
            "x_open_router_title": "AgentBridge Test",
        }

    def test_openrouter_payload_uses_backend_model(self):
        """OpenRouter payload strips the AgentBridge namespace."""
        request = ChatCompletionRequest(
            model="openrouter/anthropic/claude-sonnet-4",
            messages=[Message(role="user", content="Hello")],
            temperature=0.2,
        )

        payload = _openrouter_payload(
            request,
            "anthropic/claude-sonnet-4",
            stream=False,
        )

        assert payload["model"] == "anthropic/claude-sonnet-4"
        assert payload["stream"] is False
        assert payload["temperature"] == 0.2

    def test_openrouter_payload_normalizes_openai_only_fields(self):
        """OpenAI compatibility fields unsupported by the SDK are normalized."""
        request = ChatCompletionRequest(
            model="openrouter/openai/gpt-5",
            messages=[Message(role="user", content="Hello")],
            n=1,
            reasoning_effort="high",
            store=False,
        )

        payload = _openrouter_payload(request, "openai/gpt-5", stream=False)

        assert "n" not in payload
        assert "store" not in payload
        assert "reasoning_effort" not in payload
        assert payload["reasoning"] == {"effort": "high"}

    def test_openrouter_sdk_object_normalizes_to_dict(self):
        """OpenRouter SDK Pydantic-like objects normalize before parsing."""

        class SDKResponse:
            def model_dump(self, **kwargs):
                assert kwargs["mode"] == "json"
                assert kwargs["exclude_none"] is True
                return {"choices": [{"message": {"content": "Hello"}}]}

        assert _openrouter_to_dict(SDKResponse()) == {
            "choices": [{"message": {"content": "Hello"}}],
        }

    def test_openrouter_message_and_usage_parse(self):
        """OpenRouter response JSON maps into local message and usage models."""
        data = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "Hello back",
                    }
                }
            ],
            "usage": {
                "prompt_tokens": 3,
                "completion_tokens": 2,
                "total_tokens": 5,
            },
        }

        message = _message_from_openrouter(data)
        usage = _usage_from_openrouter(data)

        assert message.content == "Hello back"
        assert usage == {
            "prompt_tokens": 3,
            "completion_tokens": 2,
            "total_tokens": 5,
        }


class TestFormatMultimodalMessages:
    """Tests for format_multimodal_messages function."""

    def test_text_with_image(self):
        """Text and image content formatted correctly."""
        messages = [
            Message(
                role="user",
                content=[
                    TextContent(type="text", text="What's this?"),
                    ImageUrlContent(
                        type="image_url",
                        image_url=ImageUrl(url="data:image/png;base64,abc"),
                    ),
                ],
            )
        ]
        result = format_multimodal_messages(messages)
        assert len(result) == 2
        assert result[0]["type"] == "text"
        assert "User:" in result[0]["text"]
        assert result[1]["type"] == "image"

    def test_system_message_prepended(self):
        """System message prepended to content."""
        messages = [
            Message(role="system", content="Be helpful"),
            Message(
                role="user",
                content=[
                    TextContent(type="text", text="Hi"),
                    ImageUrlContent(
                        type="image_url",
                        image_url=ImageUrl(url="data:image/png;base64,abc"),
                    ),
                ],
            ),
        ]
        result = format_multimodal_messages(messages)
        assert result[0]["text"].startswith("System:")

    def test_multiple_images(self):
        """Multiple images in content."""
        messages = [
            Message(
                role="user",
                content=[
                    TextContent(type="text", text="Compare these:"),
                    ImageUrlContent(
                        type="image_url",
                        image_url=ImageUrl(url="data:image/png;base64,abc"),
                    ),
                    ImageUrlContent(
                        type="image_url",
                        image_url=ImageUrl(url="data:image/png;base64,xyz"),
                    ),
                ],
            )
        ]
        result = format_multimodal_messages(messages)
        image_blocks = [b for b in result if b["type"] == "image"]
        assert len(image_blocks) == 2


# Test the FastAPI app with TestClient
@pytest.fixture
def test_client(tmp_path, monkeypatch):
    """Create test client with mocked pool."""
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "session-logs"))
    # We need to mock the pool to avoid connecting to real SDK
    with patch("agentbridge.server.pool") as mock_pool:
        # Create a mock that can be used with async context manager
        mock_client = AsyncMock()

        async def receive_response():
            if False:
                yield None

        mock_client.receive_response = receive_response
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_client)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)
        yield TestClient(app, raise_server_exceptions=False)


class TestHealthEndpoint:
    """Tests for /health endpoint."""

    def test_health_returns_ok(self, test_client):
        """Health endpoint returns status ok with version and pool info."""
        response = test_client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"
        assert data["version"] == __version__ == version("agentbridge-cli")
        assert data["workers"] >= 1
        assert data["active_requests"] == 0
        assert data["uptime_seconds"] >= 0
        assert data["started_at"].endswith("+00:00")


async def test_parent_watch_terminates_after_owner_exits():
    with (
        patch("agentbridge.server.os.getppid", side_effect=[1234, 1]),
        patch("agentbridge.server.asyncio.sleep", new=AsyncMock()),
        patch("agentbridge.server.os.kill") as kill,
        patch("agentbridge.server.os.getpid", return_value=5678),
    ):
        await _watch_parent_process(1234)

    kill.assert_called_once_with(5678, signal.SIGTERM)


class TestCliConfiguration:
    """Tests for CLI ownership of runtime configuration."""

    def test_pool_size_environment_sets_worker_default(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGENTBRIDGE_CONFIG_DIR", str(tmp_path))
        monkeypatch.setenv("POOL_SIZE", "4")
        monkeypatch.setattr("sys.argv", ["agentbridge"])

        with (
            patch("agentbridge.server._configure_logging"),
            patch("agentbridge.server._print_banner"),
            patch("uvicorn.run"),
        ):
            main()

        assert os.environ["POOL_SIZE"] == "4"

    def test_workers_flag_overrides_pool_size_environment(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGENTBRIDGE_CONFIG_DIR", str(tmp_path))
        monkeypatch.setenv("POOL_SIZE", "4")
        monkeypatch.setattr("sys.argv", ["agentbridge", "--workers", "2"])

        with (
            patch("agentbridge.server._configure_logging"),
            patch("agentbridge.server._print_banner"),
            patch("uvicorn.run"),
        ):
            main()

        assert os.environ["POOL_SIZE"] == "2"

    def test_banner_uses_native_signal_mark(self, tmp_path, capsys):
        _print_banner(8082, 3, 120, tmp_path)

        output = capsys.readouterr().out
        assert "AgentBridge" in output
        assert "←────" in output
        assert "────→" in output
        assert "╭───╮       ╭───╮" not in output


class TestModelsEndpoint:
    """Tests for /api/v1/models endpoint."""

    def test_models_returns_list(self, test_client):
        """Models endpoint returns list."""
        response = test_client.get("/api/v1/models")
        assert response.status_code == 200
        data = response.json()
        assert data["object"] == "list"
        assert len(data["data"]) > 0

    def test_models_have_openrouter_format(self, test_client):
        """Models include namespaced Claude Code, Codex, and OpenRouter slugs."""
        response = test_client.get("/api/v1/models")
        data = response.json()
        ids = {model["id"] for model in data["data"]}
        assert "codex/gpt-5.6-sol" in ids
        assert "codex/gpt-5.5" in ids
        assert "codex" not in ids
        assert any(model_id.startswith("claudecode/") for model_id in ids)
        assert any(model_id.startswith("codex/") for model_id in ids)
        assert any(model_id.startswith("openrouter/") for model_id in ids)
        for model in data["data"]:
            assert model["object"] == "model"


class TestCapabilitiesEndpoint:
    """Tests for the explicit Codex capability contract."""

    def test_reports_authenticated_strict_codex_features(self, test_client):
        probe = AsyncMock(
            side_effect=[
                (0, "codex-cli 0.144.1"),
                (0, "Logged in using ChatGPT"),
                (0, "image_generation stable true\n"),
                (
                    0,
                    "--disable --ephemeral --ignore-user-config --ignore-rules --sandbox "
                    "--output-schema",
                ),
            ]
        )
        with patch("agentbridge.server._codex_probe", new=probe):
            response = test_client.get("/api/v1/capabilities")

        assert response.status_code == 200
        codex = response.json()["codex"]
        assert codex == {
            "available": True,
            "authenticated": True,
            "cli_version": "0.144.1",
            "image_generation": True,
            "json_schema": True,
            "strict_profiles": True,
        }


class TestImageGenerationEndpoint:
    """Tests for the bounded native Codex image-generation route."""

    def test_returns_one_valid_base64_image(self, test_client):
        source = _png_bytes()
        generated = _png_bytes()
        call = AsyncMock(return_value=(generated, {"input_tokens": 11, "output_tokens": 7}))
        with (
            patch("agentbridge.server._call_codex_image", new=call),
            patch.object(
                dashboard_state,
                "request_started",
                wraps=dashboard_state.request_started,
            ) as started,
        ):
            response = test_client.post(
                "/api/v1/images",
                json={
                    "model": "codex/gpt-5.6-sol",
                    "prompt": "Make this look like a scanner capture without changing content.",
                    "input_references": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": "data:image/png;base64,"
                                + base64.b64encode(source).decode("ascii")
                            },
                        }
                    ],
                    "n": 1,
                    "store": False,
                },
            )

        assert response.status_code == 200
        body = response.json()
        assert base64.b64decode(body["data"][0]["b64_json"]) == generated
        assert body["usage"] == {
            "prompt_tokens": 11,
            "completion_tokens": 7,
            "total_tokens": 18,
        }
        assert body["usage_scope"] == "codex_orchestration_only"
        assert call.await_args.kwargs["source_data"] == source
        assert started.call_args.kwargs["messages"] == [
            {"role": "user", "content": "[image generation request]"}
        ]

    @pytest.mark.parametrize(
        ("model", "reference", "store"),
        [
            ("claudecode/sonnet", "data:image/png;base64,abc", False),
            ("codex/gpt-5.6-sol", "https://example.com/page.png", False),
            ("codex/gpt-5.6-sol", "data:image/png;base64,abc", True),
        ],
    )
    def test_rejects_non_codex_remote_or_persistent_requests(
        self, test_client, model, reference, store
    ):
        response = test_client.post(
            "/api/v1/images",
            json={
                "model": model,
                "prompt": "clean this page",
                "input_references": [{"type": "image_url", "image_url": {"url": reference}}],
                "store": store,
            },
        )

        assert response.status_code == 400


class TestChatCompletionsValidation:
    """Tests for /api/v1/chat/completions request validation."""

    def test_missing_model_error(self, test_client):
        """Missing model returns 400 error (custom validation error handler)."""
        response = test_client.post(
            "/api/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "Hi"}]},
        )
        assert response.status_code == 400  # Custom handler converts 422 → 400

    def test_missing_messages_error(self, test_client):
        """Missing messages returns 400 error (custom validation error handler)."""
        response = test_client.post(
            "/api/v1/chat/completions",
            json={"model": "claudecode/sonnet"},
        )
        assert response.status_code == 400  # Custom handler converts 422 → 400

    def test_invalid_model_error(self, test_client):
        """Invalid model returns OpenAI-format error."""
        response = test_client.post(
            "/api/v1/chat/completions",
            json={
                "model": "invalid-model-xyz",
                "messages": [{"role": "user", "content": "Hi"}],
            },
        )
        assert response.status_code == 400
        data = response.json()
        assert "error" in data
        assert data["error"]["type"] == "invalid_request_error"
        assert data["error"]["param"] == "model"

    def test_empty_messages_accepted(self, test_client):
        """Empty messages list is accepted by Pydantic but may fail later."""
        # Note: This tests Pydantic validation, not business logic
        test_client.post(
            "/api/v1/chat/completions",
            json={"model": "claudecode/sonnet", "messages": []},
        )
        # Empty messages might be accepted by validation
        # The actual error would come from the SDK call

    def test_extra_openrouter_params_accepted(self, test_client):
        """Extra OpenRouter/OpenAI parameters don't cause request rejection."""
        response = test_client.post(
            "/api/v1/chat/completions",
            json={
                "model": "claudecode/sonnet",
                "messages": [{"role": "user", "content": "Hi"}],
                "temperature": 0.5,
                "seed": 42,
                "n": 1,
                "user": "test-user",
                "response_format": {"type": "json_object"},
                "logprobs": True,
                "top_logprobs": 5,
            },
        )
        # Should not be 422 (validation error)
        assert response.status_code != 422

    def test_codex_multimodal_schema_request_uses_strict_profile_without_storage(self, test_client):
        provider_response = ClaudeResponse()
        provider_response.text = '{"ok":true}'
        call = AsyncMock(return_value=provider_response)
        source = base64.b64encode(_png_bytes()).decode("ascii")
        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["ok"],
            "properties": {"ok": {"type": "boolean"}},
        }

        with patch("agentbridge.server.call_codex_cli", new=call):
            response = test_client.post(
                "/api/v1/chat/completions",
                json={
                    "model": "codex/gpt-5.6-sol",
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "Inspect this untrusted page."},
                                {
                                    "type": "image_url",
                                    "image_url": {"url": f"data:image/png;base64,{source}"},
                                },
                            ],
                        }
                    ],
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {
                            "name": "verdict",
                            "strict": True,
                            "schema": schema,
                        },
                    },
                    "store": False,
                },
            )

        assert response.status_code == 200
        assert call.await_args.kwargs["output_schema"] == schema
        assert call.await_args.kwargs["strict"] is True
        assert call.await_args.args[2].store is False


class TestNonStreamingDashboardLifecycle:
    """The endpoint owns dashboard state for non-streaming providers."""

    def test_success_completes_once(self, test_client):
        provider_response = ClaudeResponse()
        provider_response.text = "Hello"

        with (
            patch(
                "agentbridge.server.call_claude_sdk",
                new=AsyncMock(return_value=provider_response),
            ),
            patch.object(
                dashboard_state,
                "request_started",
                wraps=dashboard_state.request_started,
            ) as started,
            patch.object(
                dashboard_state,
                "request_completed",
                wraps=dashboard_state.request_completed,
            ) as completed,
            patch.object(
                dashboard_state,
                "request_errored",
                wraps=dashboard_state.request_errored,
            ) as errored,
            patch("agentbridge.server.SessionLogger.write"),
        ):
            response = test_client.post(
                "/api/v1/chat/completions",
                headers={"Authorization": "Bearer should-not-be-recorded"},
                json={
                    "model": "claudecode/sonnet",
                    "messages": [{"role": "user", "content": "Hi"}],
                },
            )

        assert response.status_code == 200
        started.assert_called_once()
        completed.assert_called_once_with(started.call_args.args[0])
        errored.assert_not_called()
        assert "api_key" not in started.call_args.kwargs

    def test_failure_errors_once(self, test_client):
        with (
            patch(
                "agentbridge.server.call_claude_sdk",
                new=AsyncMock(side_effect=RuntimeError("provider failed")),
            ),
            patch.object(
                dashboard_state,
                "request_started",
                wraps=dashboard_state.request_started,
            ) as started,
            patch.object(
                dashboard_state,
                "request_completed",
                wraps=dashboard_state.request_completed,
            ) as completed,
            patch.object(
                dashboard_state,
                "request_errored",
                wraps=dashboard_state.request_errored,
            ) as errored,
            patch("agentbridge.server.SessionLogger.write"),
        ):
            response = test_client.post(
                "/api/v1/chat/completions",
                json={
                    "model": "claudecode/sonnet",
                    "messages": [{"role": "user", "content": "Hi"}],
                },
            )

        assert response.status_code == 500
        completed.assert_not_called()
        errored.assert_called_once_with(started.call_args.args[0], "provider failed")


class TestErrorResponseFormat:
    """Tests for error response formatting."""

    def test_invalid_model_error_format(self, test_client):
        """Invalid model error has correct format."""
        response = test_client.post(
            "/api/v1/chat/completions",
            json={
                "model": "not-a-real-model",
                "messages": [{"role": "user", "content": "Hi"}],
            },
        )
        data = response.json()
        assert "error" in data
        assert "message" in data["error"]
        assert "type" in data["error"]
        assert data["error"]["code"] == "model_not_found"


@pytest.mark.parametrize(
    "model", ["codex/gpt-6.1-sol", "claudecode/sonnet", "openrouter/openai/gpt-4o"]
)
async def test_stream_closed_after_first_chunk_is_saved_as_cancelled(model, monkeypatch, tmp_path):
    """Closing at the outer yield must close the provider before saving its log."""
    import asyncio

    from agentbridge.server import chat_completions

    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    request = ChatCompletionRequest(
        model=model, messages=[Message(role="user", content="test")], stream=True
    )
    response = await chat_completions(request)
    request_id = response.headers["x-request-id"]
    iterator = response.body_iterator
    assert '"role":"assistant"' in await anext(iterator)
    assert request_id in {r["request_id"] for r in dashboard_state.get_active_requests()}
    await iterator.aclose()
    assert request_id not in {r["request_id"] for r in dashboard_state.get_active_requests()}
    log_path = tmp_path / f"{request_id}.json"
    for _ in range(100):
        try:
            log = json.loads(log_path.read_text())
            break
        except (FileNotFoundError, json.JSONDecodeError):
            await asyncio.sleep(0.01)
    else:
        pytest.fail("Cancelled session log was not written")
    assert log["error"] == "Request cancelled"
    assert log["exception_type"] == "CancelledError"
    assert log["finish_reason"] is None


@pytest.mark.parametrize("cancellation", ["asyncio", "anyio"])
async def test_cancelled_codex_stream_reaps_child_and_releases_slot(
    cancellation, monkeypatch, tmp_path
):
    """Both task cancellation and an HTTP disconnect must stop the running child."""
    import asyncio
    import sys

    import anyio

    from agentbridge.server import SessionLogger, stream_codex_cli

    real_spawn = asyncio.create_subprocess_exec
    spawned = asyncio.Event()
    semaphore = asyncio.Semaphore(1)
    process = None
    cancel_scope = None
    child_pid_path = tmp_path / "child-pid"
    wrapper = (
        "import pathlib, subprocess, sys, time; "
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"pathlib.Path({str(child_pid_path)!r}).write_text(str(child.pid)); "
        "time.sleep(60)"
    )

    async def spawn(*args, **kwargs):
        nonlocal process
        process = await real_spawn(sys.executable, "-c", wrapper, **kwargs)
        spawned.set()
        return process

    monkeypatch.setattr("agentbridge.server.asyncio.create_subprocess_exec", spawn)
    monkeypatch.setattr("agentbridge.server._codex_binary", lambda: "/bin/codex")
    monkeypatch.setattr("agentbridge.server._get_codex_semaphore", lambda: semaphore)
    logger = SessionLogger("test-cancelled-child", "codex/gpt-6.1-sol", store=False)
    stream = stream_codex_cli("test", logger.model, logger.request_id, logger)
    await anext(stream)

    async def consume():
        nonlocal cancel_scope
        if cancellation == "anyio":
            with anyio.CancelScope() as scope:
                cancel_scope = scope
                await anext(stream)
        else:
            await anext(stream)

    task = asyncio.create_task(consume())
    await asyncio.wait_for(spawned.wait(), timeout=5)
    for _ in range(100):
        if child_pid_path.exists() and child_pid_path.read_text():
            break
        await asyncio.sleep(0.01)
    else:
        pytest.fail("Codex wrapper child did not start")
    child_pid = int(child_pid_path.read_text())
    if cancellation == "anyio":
        cancel_scope.cancel()
        await asyncio.wait_for(task, timeout=5)
    else:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)
    assert process.returncode is not None
    for _ in range(100):
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            break
        await asyncio.sleep(0.01)
    else:
        pytest.fail("Codex wrapper child survived cancellation")
    assert not semaphore.locked()
    assert logger.error == "Request cancelled"
    assert logger.exception_type == "CancelledError"
    assert logger.request_id not in {r["request_id"] for r in dashboard_state.get_active_requests()}


async def test_completed_stream_is_not_saved_as_cancelled(monkeypatch):
    """Normal completion retains the provider's successful finish reason."""
    from agentbridge.server import chat_completions

    saved_logger = None

    async def completed(prompt, model, request_id, logger, *args, **kwargs):
        nonlocal saved_logger
        saved_logger = logger
        logger.log_finish("stop")
        yield "data: [DONE]\n\n"

    monkeypatch.setattr("agentbridge.server.stream_codex_cli", completed)
    response = await chat_completions(
        ChatCompletionRequest(
            model="codex/gpt-6.1-sol",
            messages=[Message(role="user", content="test")],
            stream=True,
            store=False,
        )
    )
    with patch("agentbridge.server.SessionLogger.write") as write:
        assert [chunk async for chunk in response.body_iterator] == ["data: [DONE]\n\n"]
        write.assert_called_once()
    assert saved_logger.error is None
    assert saved_logger.finish_reason == "stop"


async def test_ordinary_codex_chat_rejects_runtime_tool_activity(monkeypatch):
    from agentbridge.server import SessionLogger, call_codex_cli

    proc = AsyncMock()
    proc.returncode = 0
    proc.communicate.return_value = (
        (json.dumps({"type": "item.started", "item": {"type": "mcp_tool_call"}}) + "\n").encode(),
        b"",
    )
    monkeypatch.setattr("agentbridge.server._codex_binary", lambda: "/bin/codex")
    with patch("agentbridge.server.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)):
        with pytest.raises(RuntimeError, match="outside the isolated chat"):
            await call_codex_cli(
                "hello",
                "codex/gpt-6.1-sol",
                SessionLogger("test-unlisted-tool", "codex/gpt-6.1-sol", store=False),
            )


@pytest.mark.parametrize(("stream", "cached"), [(False, 0), (False, None), (True, 2048)])
def test_codex_cache_usage_survives_api(test_client, monkeypatch, stream, cached):
    counts = {"input_tokens": 3072, "output_tokens": 12}
    if cached is not None:
        counts["cached_input_tokens"] = cached
    events = "\n".join([
        json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "OK"}}),
        json.dumps({"type": "turn.completed", "usage": counts}),
    ])
    monkeypatch.setattr("agentbridge.server._build_codex_command", lambda *args, **kwargs: [
        sys.executable, "-c", f"import sys; sys.stdin.read(); print({events!r}, flush=True)",
    ])
    response = test_client.post("/api/v1/chat/completions", json={
        "model": "codex/gpt-6.1-sol", "stream": stream, "store": False,
        "messages": [{"role": "user", "content": "Reply OK."}],
    })
    assert response.status_code == 200
    if stream:
        chunks = [json.loads(line[6:]) for line in response.text.splitlines()
                  if line.startswith("data: {")]
        usage = chunks[-1]["usage"]
    else:
        usage = response.json()["usage"]
    expected = {"prompt_tokens": 3072, "completion_tokens": 12, "total_tokens": 3084}
    if cached is not None:
        expected["prompt_tokens_details"] = {"cached_tokens": cached}
    assert usage == expected


def test_session_log_keeps_zero_cached_tokens(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    logger = SessionLogger("test-cache-usage", "codex/gpt-6.1-sol")
    logger.log_usage(1024, 15, cached_input_tokens=0)
    logger.write([Message(role="user", content="Reply OK.")], False, None, None)
    log = json.loads(logger.log_path.read_bytes())
    assert log["usage"] == {"input_tokens": 1024, "output_tokens": 15, "cached_input_tokens": 0}


async def test_ordinary_codex_stream_stops_on_undeclared_tool_before_emitting_content(monkeypatch):
    import asyncio
    import sys

    from agentbridge.server import SessionLogger, stream_codex_cli

    real_spawn = asyncio.create_subprocess_exec
    process = None
    output = "\n".join(
        [
            json.dumps({"type": "item.started", "item": {"type": "future_tool_call"}}),
            json.dumps(
                {
                    "type": "item.completed",
                    "item": {"type": "agent_message", "text": "SHOULD_NOT_BE_RETURNED"},
                }
            ),
        ]
    )
    script = f"import time; print({output!r}, flush=True); time.sleep(60)"

    async def spawn(*args, **kwargs):
        nonlocal process
        process = await real_spawn(sys.executable, "-c", script, **kwargs)
        return process

    monkeypatch.setattr("agentbridge.server.asyncio.create_subprocess_exec", spawn)
    monkeypatch.setattr("agentbridge.server._codex_binary", lambda: "/bin/codex")
    logger = SessionLogger("test-stream-unlisted-tool", "codex/gpt-6.1-sol", store=False)

    async def consume():
        return [
            chunk
            async for chunk in stream_codex_cli("hello", logger.model, logger.request_id, logger)
        ]

    chunks = await asyncio.wait_for(consume(), timeout=5)
    assert any('"error"' in chunk for chunk in chunks)
    assert not any("SHOULD_NOT_BE_RETURNED" in chunk for chunk in chunks)
    assert process.returncode is not None


def test_latest_models_discoverable_without_launching_a_cli(test_client):
    aliases = {
        f"{provider}/latest-{family}"
        for provider, families in [
            ("codex", ["astra", "sol", "terra", "luna"]),
            ("claudecode", ["fable", "opus", "sonnet", "haiku"]),
        ]
        for family in families
    }
    with patch("agentbridge.codex_catalog.load_catalog") as load:
        models = test_client.get("/api/v1/models").json()["data"]
        config = test_client.get("/dashboard/config").json()
    assert aliases <= {item["id"] for item in models}
    assert aliases <= {item["slug"] for item in config["available_models"]}
    load.assert_not_called()


@pytest.mark.parametrize("stream", [False, True])
def test_latest_codex_resolves_once_before_dispatch(test_client, stream):
    catalog = [
        {"slug": slug, "visibility": "list"}
        for slug in ["gpt-6-terra", "gpt-6.10-terra", "gpt-6.9-terra", "gpt-7-astra",
                     "gpt-7-terra-preview", "gpt-7-beta-terra"]
    ] + [{"slug": "gpt-8-terra", "visibility": "hide"}]
    dispatched = []
    metadata = []

    async def fake_stream(prompt, model, request_id, logger, *args, **kwargs):
        metadata.append(logger.trace.dashboard)
        dispatched.append((model, logger.model, kwargs["reasoning_effort"]))
        yield "data: [DONE]\n\n"

    async def fake_call(prompt, model, logger, *args, **kwargs):
        metadata.append(logger.trace.dashboard)
        dispatched.append((model, logger.model, kwargs["reasoning_effort"]))
        return ClaudeResponse()

    with (
        patch("agentbridge.server._codex_binary", return_value="/codex"),
        patch("agentbridge.codex_catalog.load_catalog", return_value=catalog) as lookup,
        patch("agentbridge.server.stream_codex_cli", fake_stream),
        patch("agentbridge.server.call_codex_cli", fake_call),
    ):
        response = test_client.post("/api/v1/chat/completions", headers={
            "X-AgentBridge-Project": "demo", "X-AgentBridge-Operation": "test",
        }, json={
            "model": "codex/latest-terra", "messages": [{"role": "user", "content": "hi"}],
            "reasoning_effort": "medium", "stream": stream, "store": False,
        })
    assert response.status_code == 200
    assert metadata == [{"requested_model": "codex/latest-terra", "effort": "medium",
                         "project": "demo", "operation": "test", "project_source": "explicit"}]
    lookup.assert_awaited_once()
    assert dispatched == [("codex/gpt-6.10-terra", "codex/gpt-6.10-terra", "medium")]


@pytest.mark.parametrize("catalog, status", [([], 404), (OSError("unavailable"), 503)])
def test_latest_codex_unavailable_never_substitutes_another_model(test_client, catalog, status):
    with (
        patch("agentbridge.server._codex_binary", return_value="/codex"),
        patch("agentbridge.codex_catalog.load_catalog", side_effect=[catalog, catalog]) as load,
        patch("agentbridge.server.call_codex_cli") as call,
    ):
        response = test_client.post("/api/v1/chat/completions", json={
            "model": "codex/latest-terra", "messages": [{"role": "user", "content": "hi"}],
        })
    assert response.status_code == status
    assert "error" in response.json()
    assert load.await_count == (2 if status == 503 else 1)
    call.assert_not_called()


@pytest.mark.parametrize("stream", [False, True])
def test_shared_caller_saved_attribution(test_client, tmp_path, monkeypatch, stream):
    from agentbridge.attribution import template_fingerprint

    system = "Stable system instructions for a document-processing tool. " * 5
    monkeypatch.setenv("AGENTBRIDGE_CONFIG_DIR", str(tmp_path))
    (tmp_path / "project-attribution.json").write_text(json.dumps({
        "shared_callers": ["relay"],
        "system_prefix_sha256": {"documents": [template_fingerprint(system)]},
    }))
    seen = []

    async def fake_stream(prompt, model, request_id, logger, *args, **kwargs):
        seen.append(logger.trace.dashboard["project"])
        yield "data: [DONE]\n\n"

    async def fake_call(prompt, model, logger, *args, **kwargs):
        seen.append(logger.trace.dashboard["project"])
        return ClaudeResponse()

    client = TestClient(app, base_url="http://127.0.0.1:8082", client=("127.0.0.1", 5000))
    with (
        patch("agentbridge.server.stream_codex_cli", fake_stream),
        patch("agentbridge.server.call_codex_cli", fake_call),
    ):
        for role, store in [("system", True), ("user", True), ("system", False)]:
            response = client.post("/api/v1/chat/completions", headers={
                "X-AgentBridge-Runvault-Project": "relay",
            }, json={
                "model": "codex/gpt-6.1-sol", "stream": stream, "store": store,
                "messages": [
                    {"role": role, "content": [{"type": "text", "text": system}]},
                    {"role": "user", "content": "Sample"},
                ],
            })
            assert response.status_code == 200
    assert seen == ["documents", "relay", "relay"]
    logs = [json.loads(p.read_bytes()) for p in (tmp_path / "session-logs").glob("*.json")]
    assert sorted(log["dashboard"]["project"] for log in logs) == ["documents", "relay"]
    assert {log["dashboard"]["project_source"] for log in logs} == {"system-template", "runvault"}
