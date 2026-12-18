"""The shared Codex parent stays in memory and fork usage is per turn."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException, Request
from pydantic import ValidationError

from agentbridge.batch_runs import (
    BatchRunError,
    BatchRunRequest,
    create_batch_runs_router,
    run_batches,
    run_turn,
)
from agentbridge.dashboard import DashboardState


def batch_request(**overrides):
    data = {
        "model": "codex/gpt-6.2-sol",
        "reasoning_effort": "low",
        "instructions": "Translate the specified cues.",
        "shared_context": "c00001|ここで待って。\nc00002|はい。",
        "batches": [
            {"id": "a", "prompt": "Translate c00001."},
            {"id": "b", "prompt": "Translate c00002."},
        ],
    }
    return BatchRunRequest.model_validate({**data, **overrides})


@pytest.mark.parametrize(
    "overrides",
    [
        {"model": "claudecode/haiku"},
        {"batches": [{"id": "a", "prompt": "first"}, {"id": "a", "prompt": "second"}]},
        {"tools": []},
    ],
)
def test_reject_unsupported_batch_requests(overrides):
    with pytest.raises(ValidationError):
        batch_request(**overrides)


async def test_fork_from_the_same_parent_with_only_the_batch_prompt():
    rpc = AsyncMock()
    rpc.request.side_effect = [
        {"thread": {"id": "parent", "path": None}},
        {"thread": {"id": "a", "path": None}},
        {"thread": {"id": "b", "path": None}},
    ]

    @asynccontextmanager
    async def launcher(_binary, *, client_name, extra_config):
        assert client_name == "agentbridge_batch_runs"
        store_id = extra_config[0].split('id="')[1].split('"')[0]
        rpc.config = {"experimental_thread_store": {"type": "in_memory", "id": store_id}}
        yield rpc, "/tmp/test", {}

    warm = {"usage": {"input_tokens": 500, "cached_input_tokens": 0}, "output": "READY"}
    reply = {"usage": {"input_tokens": 520, "cached_input_tokens": 500}, "output": "text"}
    for result in (warm, reply):
        for field in ("output_tokens", "cache_write_input_tokens", "reasoning_output_tokens"):
            result["usage"][field] = None
    inherited = {"inputTokens": 500, "cachedInputTokens": 0}
    request = batch_request()
    with (
        patch("agentbridge.batch_runs.isolated_app_server", launcher),
        patch(
            "agentbridge.batch_runs.run_turn",
            AsyncMock(side_effect=[(warm, inherited), (reply, {}), (reply, {})]),
        ) as turn,
    ):
        result = await run_batches(request, "/codex")
    messages = [call.args for call in rpc.request.await_args_list]
    assert [method for method, _ in messages] == ["thread/start", "thread/fork", "thread/fork"]
    assert messages[0][1]["ephemeral"] is False
    assert messages[1][1] == messages[2][1] == {
        "threadId": "parent", "experimentalPredictionMode": True, "ephemeral": True,
    }
    assert [call.args[1] for call in turn.await_args_list] == ["parent", "a", "b"]
    assert [call.args[4] for call in turn.await_args_list] == [
        request.shared_context, request.batches[0].prompt, request.batches[1].prompt,
    ]
    assert result["usage"]["input_tokens"] == 1540
    assert result["usage"]["cached_input_tokens"] == 1000
    assert result["usage"]["output_tokens"] is None


async def test_single_batch_starts_one_model_turn_with_context_before_the_prompt():
    rpc = AsyncMock()
    rpc.request.side_effect = [
        {"thread": {"id": "single", "path": None}},
        {"turn": {"id": "translation"}},
    ]
    event = {"threadId": "single", "turnId": "translation"}
    rpc.receive.side_effect = [
        {"method": "thread/tokenUsage/updated", "params": {
            **event, "tokenUsage": {"modelContextWindow": 50_000, "last": {
                "inputTokens": 520, "cachedInputTokens": 128, "cacheWriteInputTokens": 0,
                "outputTokens": 12, "reasoningOutputTokens": 0,
            }},
        }},
        {"method": "item/completed", "params": {
            **event, "item": {"type": "agentMessage", "text": "c00001|Wait here."},
        }},
        {"method": "turn/completed", "params": {
            **event, "turn": {"id": "translation", "status": "completed"},
        }},
    ]

    @asynccontextmanager
    async def launcher(_binary, *, client_name, extra_config):
        assert client_name == "agentbridge_batch_runs"
        store_id = extra_config[0].split('id="')[1].split('"')[0]
        rpc.config = {"experimental_thread_store": {"type": "in_memory", "id": store_id}}
        yield rpc, "/tmp/test", {}

    request = batch_request(
        batches=[{"id": "a", "prompt": "Translate c00001."}], minimum_context_window=40_000,
    )
    with patch("agentbridge.batch_runs.isolated_app_server", launcher):
        result = await run_batches(request, "/codex")

    messages = [call.args for call in rpc.request.await_args_list]
    assert [method for method, _ in messages] == ["thread/start", "turn/start"]
    assert messages[0][1]["ephemeral"] is True
    assert messages[1][1]["input"] == [{"type": "text", "text": (
        f"{request.shared_context}\n\n{request.batches[0].prompt}"
    )}]
    assert result["warmup"] is None
    [batch] = result["batches"]
    assert batch["output"] == "c00001|Wait here."
    assert batch["usage"] == result["usage"]
    assert result["usage"]["input_tokens"] == 520
    assert result["usage"]["cached_input_tokens"] == 128


async def test_usage_excludes_inherited_and_unrelated_turns():
    rpc = AsyncMock()

    def notification(turn_id, total):
        return {
            "method": "thread/tokenUsage/updated",
            "params": {
                "threadId": "fork",
                "turnId": turn_id,
                "tokenUsage": {"total": total},
            },
        }

    async def start_turn(_method, _params, *, notifications):
        notifications.append(notification("parent-turn", {"inputTokens": 800}))
        return {"turn": {"id": "fork-turn"}}

    rpc.request.side_effect = start_turn
    rpc.receive.side_effect = [
        notification("fork-turn", {"inputTokens": 1630, "cachedInputTokens": 770}),
        {
            "method": "item/completed",
            "params": {
                "threadId": "fork",
                "turnId": "fork-turn",
                "item": {"type": "agentMessage", "text": "c00001|Wait here."},
            },
        },
        {
            "method": "turn/completed",
            "params": {
                "threadId": "fork",
                "turn": {"id": "fork-turn", "status": "completed"},
            },
        },
    ]
    result, _ = await run_turn(rpc, "fork", "gpt-6.2-sol", "low", "cue", {})
    assert result["usage"]["input_tokens"] == 830
    assert result["usage"]["cached_input_tokens"] is None


async def test_compaction_fails_clearly_instead_of_translating_from_reduced_context():
    rpc = AsyncMock()
    rpc.request.return_value = {"turn": {"id": "fork-turn"}}
    rpc.receive.return_value = {
        "method": "item/completed",
        "params": {
            "threadId": "fork",
            "turnId": "fork-turn",
            "item": {"type": "contextCompaction"},
        },
    }
    with pytest.raises(BatchRunError, match="compacted the shared context"):
        await run_turn(rpc, "fork", "gpt-6.2-sol", "low", "cue", {})


async def test_refuses_disk_store_before_creating_a_parent():
    rpc = AsyncMock()
    rpc.config = {"experimental_thread_store": {"type": "local"}}

    @asynccontextmanager
    async def launcher(*_args, **_kwargs):
        yield rpc, "/tmp/test", {}

    with patch("agentbridge.batch_runs.isolated_app_server", launcher):
        with pytest.raises(BatchRunError, match="isolate"):
            await run_batches(batch_request(), "/codex")
    rpc.request.assert_not_called()



async def test_client_disconnect_cancels_run_and_releases_worker():
    started = asyncio.Event()
    stopped = asyncio.Event()
    state = DashboardState()
    seen = []
    semaphore = asyncio.Semaphore(1)

    async def run(_request, _binary):
        started.set()
        try:
            await asyncio.Future()
        finally:
            stopped.set()

    async def disconnect():
        await started.wait()
        seen.extend(state.get_active_requests())
        return {"type": "http.disconnect"}

    router = create_batch_runs_router(lambda: "/codex", lambda: semaphore, dashboard=state)
    request = Request(
        {"type": "http", "headers": [(b"x-agentbridge-project", b"sample")]}, receive=disconnect
    )
    with patch("agentbridge.batch_runs.run_batches", run), pytest.raises(HTTPException) as error:
        await router.routes[0].endpoint(batch_request(), request)
    assert error.value.status_code == 499
    assert stopped.is_set()
    [row] = seen
    assert row["dashboard"] == {
        "project": "sample", "project_source": "explicit", "operation": "Batch",
    }
    assert not row["has_log"] and not row["messages"]
    assert not state.get_active_requests() and not state.recent_runs
    assert not semaphore.locked()


async def test_fork_turns_are_concurrent_and_results_stay_in_source_order():
    from agentbridge.batch_runs import BatchTurn, run_turns

    rpc = AsyncMock()
    turns = [BatchTurn("first", "cue one", {}), BatchTurn("second", "cue two", {})]

    def item(thread):
        return {
            "method": "item/completed",
            "params": {
                "threadId": thread,
                "turnId": thread + "-turn",
                "item": {"type": "agentMessage", "text": f"text for {thread}"},
            },
        }

    def completed(thread):
        return {
            "method": "turn/completed",
            "params": {
                "threadId": thread,
                "turn": {"id": thread + "-turn", "status": "completed"},
            },
        }

    async def start_turn(_method, params, *, notifications):
        thread = params["threadId"]
        if thread == "second":
            # First fork is running while the second turn starts.
            notifications.append(item("first"))
        return {"turn": {"id": thread + "-turn"}}

    rpc.request.side_effect = start_turn
    rpc.receive.side_effect = [item("second"), completed("second"), completed("first")]
    await run_turns(rpc, turns, "gpt-6.2-sol", "low")
    assert [turn.result["output"] for turn in turns] == ["text for first", "text for second"]


async def test_parallelism_shares_configured_worker_limit():
    request = batch_request(parallelism=2)
    router = create_batch_runs_router(lambda: "/codex", lambda: asyncio.Semaphore(1))
    http_request = Request({"type": "http"})
    with pytest.raises(HTTPException) as error:
        await router.routes[0].endpoint(request, http_request)
    assert error.value.status_code == 400


async def test_runtime_context_drift_stops_job_before_forking():
    rpc = AsyncMock()
    rpc.request.return_value = {"thread": {"id": "parent", "path": None}}

    @asynccontextmanager
    async def launcher(_binary, *, client_name, extra_config):
        store_id = extra_config[0].split('id="')[1].split('"')[0]
        rpc.config = {"experimental_thread_store": {"type": "in_memory", "id": store_id}}
        yield rpc, "/tmp/test", {}

    request = batch_request(minimum_context_window=40_000)
    warmup = AsyncMock(return_value=({"output": "READY", "model_context_window": 32_000}, {}))
    with (
        patch("agentbridge.batch_runs.isolated_app_server", launcher),
        patch("agentbridge.batch_runs.run_turn", warmup),
        pytest.raises(BatchRunError, match="smaller than the batch plan"),
    ):
        await run_batches(request, "/codex")
    assert [method.args[0] for method in rpc.request.await_args_list] == ["thread/start"]
