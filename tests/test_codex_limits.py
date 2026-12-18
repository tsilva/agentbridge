"""The public budget matches Codex's model-specific route configuration."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from agentbridge.codex_limits import create_codex_limits_router, effective_limits

SOL_CATALOG = {
    "slug": "gpt-6.2-sol",
    "context_window": 500_000,
    "max_context_window": 872_000,
    "effective_context_window_percent": 95,
}


@pytest.mark.parametrize(
    ("config", "effective", "compaction"),
    [
        ({}, 475_000, 450_000),
        ({"model_context_window": 200_000}, 190_000, 180_000),
        (
            {"model_context_window": 1_050_000, "model_auto_compact_token_limit": 400_000},
            828_400, 400_000,
        ),
    ],
)
def test_resolves_native_effective_window(config, effective, compaction):
    result = effective_limits(SOL_CATALOG, config)
    assert result["context_window_tokens"] == effective
    assert result["auto_compact_token_limit"] == compaction


def test_missing_window_does_not_invent_metadata():
    with pytest.raises(ValueError, match="usable model window"):
        effective_limits({}, {})


async def test_endpoint_advertises_only_matching_native_model():
    @asynccontextmanager
    async def fake_app_server(_binary, *, client_name):
        assert client_name == "agentbridge_model_limits"
        yield SimpleNamespace(config={}), "/tmp/fixture", {}

    router = create_codex_limits_router(lambda: "/codex")
    route = router.routes[0]
    with (
        patch("agentbridge.codex_limits.isolated_app_server", fake_app_server),
        patch("agentbridge.codex_limits.load_catalog", AsyncMock(return_value=[SOL_CATALOG])),
    ):
        result = await route.endpoint("codex/gpt-6.2-sol")
        assert result["model"] == "codex/gpt-6.2-sol"
        assert result["context_window_tokens"] == 475_000
        with pytest.raises(HTTPException) as error:
            await route.endpoint("codex/unlisted")
        assert error.value.status_code == 404


async def test_latest_limits_use_same_catalog_as_the_selected_entry():
    @asynccontextmanager
    async def fake_server(*args, **kwargs):
        yield SimpleNamespace(config={}), "/tmp/fixture", {}

    catalog = [dict(SOL_CATALOG, visibility="list"), dict(SOL_CATALOG, slug="gpt-6.3-sol",
                                                        visibility="hide")]
    route = create_codex_limits_router(lambda: "/codex").routes[0]
    with (
        patch("agentbridge.codex_limits.isolated_app_server", fake_server),
        patch("agentbridge.codex_limits.load_catalog", AsyncMock(return_value=catalog)) as load,
    ):
        result = await route.endpoint("codex/latest-sol")
    load.assert_awaited_once()
    assert result["model"] == "codex/latest-sol"
    assert result["resolved_model"] == "codex/gpt-6.2-sol"
    assert result["context_window_tokens"] == 475_000
