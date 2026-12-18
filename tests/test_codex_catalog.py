"""Timeouts and cancellation must not misroute or duplicate Codex requests."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from agentbridge import codex_catalog as catalog

SOL = {"slug": "gpt-6.2-sol", "visibility": "list"}


async def test_burst_shares_retry_and_next_request_observes_new_version(monkeypatch):
    calls = 0

    async def load(binary, directory):
        nonlocal calls
        calls += 1
        if calls == 1:
            await asyncio.sleep(10)
        if calls == 2:
            return [SOL]
        return [dict(SOL, slug="gpt-6.3-sol")]

    monkeypatch.setattr(catalog, "load_catalog", load)
    monkeypatch.setattr(catalog, "_ATTEMPT_SECONDS", 0.05)
    results = await asyncio.gather(*(
        catalog.resolve_latest("codex/latest-sol", lambda: "/codex") for _ in range(12)
    ))
    assert results == ["codex/gpt-6.2-sol"] * 12
    assert calls == 2
    assert await catalog.resolve_latest("codex/latest-sol", lambda: "/codex") == (
        "codex/gpt-6.3-sol"
    )
    assert calls == 3


async def test_preview_cancellation_cannot_cancel_dispatch(monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()

    async def read(binary, directory):
        started.set()
        await release.wait()
        return [SOL]

    load = AsyncMock(side_effect=read)
    monkeypatch.setattr(catalog, "load_catalog", load)
    preview = asyncio.create_task(catalog.alias_targets(lambda: "/codex"))
    await started.wait()
    dispatch = asyncio.create_task(
        catalog.resolve_latest("codex/latest-sol", lambda: "/codex")
    )
    await asyncio.sleep(0)
    preview.cancel()
    with pytest.raises(asyncio.CancelledError):
        await preview
    release.set()
    assert await dispatch == "codex/gpt-6.2-sol"
    load.assert_awaited_once()


async def test_catalogs_do_not_cross_executables(monkeypatch):
    async def read(binary, directory):
        return [dict(SOL, slug=f"gpt-{binary}-sol")]

    monkeypatch.setattr(catalog, "load_catalog", read)
    a, b = await asyncio.gather(
        catalog.resolve_latest("codex/latest-sol", lambda: "6.2"),
        catalog.resolve_latest("codex/latest-sol", lambda: "6.3"),
    )
    assert (a, b) == ("codex/gpt-6.2-sol", "codex/gpt-6.3-sol")
