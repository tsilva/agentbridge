"""Model context limits as resolved by the Codex app-server configuration."""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress

from fastapi import APIRouter, HTTPException

from .external_tools import isolated_app_server
from .models import resolve_model_request


def positive(value):
    return value if type(value) is int and value > 0 else None


def effective_limits(entry: dict, config: dict) -> dict:
    """Mirror Codex's window override, usable-window and compaction formulas."""
    catalog_context = positive(entry.get("context_window"))
    catalog_max = positive(entry.get("max_context_window"))
    override = positive(config.get("model_context_window"))
    raw = catalog_context or catalog_max
    if override:
        raw = min(override, catalog_max) if catalog_max else override
    percent = positive(entry.get("effective_context_window_percent"))
    if raw is None or percent is None or percent > 100:
        raise ValueError("Codex catalog did not report a usable model window")

    effective = raw * percent // 100
    if not effective:
        raise ValueError("Codex catalog did not report a usable model window")
    compaction = raw * 9 // 10
    configured_compaction = config.get("model_auto_compact_token_limit")
    if configured_compaction is None:
        configured_compaction = entry.get("auto_compact_token_limit")
    if type(configured_compaction) is int and configured_compaction >= 0:
        compaction = min(compaction, configured_compaction)

    return {
        "catalog_context_window_tokens": catalog_context,
        "catalog_max_context_window_tokens": catalog_max,
        "resolved_context_window_tokens": raw,
        "context_window_tokens": effective,
        "auto_compact_token_limit": compaction,
        "source": "codex_catalog_and_app_server_config",
    }


async def load_catalog(binary: str, directory: str) -> list[dict]:
    process = await asyncio.create_subprocess_exec(
        binary, "debug", "models",
        cwd=directory,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        stdout, _ = await process.communicate()
        if process.returncode != 0:
            raise RuntimeError("Codex model catalog command failed")
        return json.loads(stdout)["models"]
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()


def create_codex_limits_router(binary_fn) -> APIRouter:
    router = APIRouter()
    lookup = asyncio.Lock()

    @router.get("/api/v1/codex/model-limits")
    async def model_limits(model: str):
        resolution = resolve_model_request(model)
        if resolution.provider != "codex":
            raise HTTPException(400, "Context lookup requires a codex/ model")
        try:
            async with asyncio.timeout(20), lookup:
                binary = binary_fn()
                async with isolated_app_server(
                    binary, client_name="agentbridge_model_limits",
                ) as (rpc, directory, _):
                    entries = await load_catalog(binary, directory)
                    entry = next(
                        (item for item in entries if item["slug"] == resolution.model), None,
                    )
                    if entry is None:
                        raise HTTPException(404, "Codex catalog does not advertise this model")
                    return {"model": model, **effective_limits(entry, rpc.config)}
        except (OSError, RuntimeError, TimeoutError, KeyError, ValueError) as exc:
            raise HTTPException(503, "Codex model context metadata is unavailable") from exc

    return router
