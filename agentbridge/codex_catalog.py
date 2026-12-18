"""Resolve opt-in Codex family aliases against the configured CLI's model list."""

import asyncio
import json
import re
import tempfile
from contextlib import suppress

from fastapi import HTTPException

from .models import LATEST_ALIASES, resolve_model_request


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
        entries = json.loads(stdout)["models"]
        if not isinstance(entries, list) or not all(isinstance(item, dict) for item in entries):
            raise ValueError("Invalid Codex model catalog")
        return entries
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()


def catalog_model(model: str, entries: list[dict]) -> dict | None:
    """Pick only visible, stable releases in the requested family, by numeric version."""
    family = LATEST_ALIASES["codex"].get(model)
    if not family:
        return next((entry for entry in entries if entry.get("slug") == model), None)
    pattern = re.compile(rf"gpt-([0-9]+(?:\.[0-9]+)*)-{family}")
    versions = {}
    for entry in entries:
        slug = entry.get("slug")
        if entry.get("visibility") != "list" or not isinstance(slug, str):
            continue
        if match := pattern.fullmatch(slug):
            versions[tuple(map(int, match[1].split(".")))] = entry
    return versions[max(versions)] if versions else None


_ATTEMPT_SECONDS = 30
_pending: dict[tuple[asyncio.AbstractEventLoop, str], asyncio.Task] = {}


async def _read_catalog(binary: str) -> list[dict]:
    # Retry only discovery, before any inference starts. A valid catalog with
    # no matching family is authoritative and must never trigger a fallback.
    for attempt in range(2):
        try:
            async with asyncio.timeout(_ATTEMPT_SECONDS):
                with tempfile.TemporaryDirectory(prefix="agentbridge-catalog-") as directory:
                    return await load_catalog(binary, directory)
        except (OSError, RuntimeError, KeyError, TypeError, ValueError):
            if attempt:
                raise
            await asyncio.sleep(0.25)


async def _catalog(binary: str) -> list[dict]:
    """Share only in-flight discovery. Never retain a previous account's models."""
    key = (asyncio.get_running_loop(), binary)
    task = _pending.get(key)
    if task is None or task.done():
        task = asyncio.create_task(_read_catalog(binary))
        _pending[key] = task

        def finished(done):
            if _pending.get(key) is done:
                del _pending[key]
            if not done.cancelled():
                done.exception()  # The preview may already have timed out.

        task.add_done_callback(finished)
    # A cancelled preview cannot kill another request's catalog lookup.
    return await asyncio.shield(task)


async def resolve_latest(model: str, binary_fn) -> str:
    """Return a concrete namespaced ID once per request, before starting any turn."""
    resolution = resolve_model_request(model)
    if resolution.provider != "codex" or resolution.model not in LATEST_ALIASES["codex"]:
        return model
    try:
        entries = await _catalog(binary_fn())
        entry = catalog_model(resolution.model, entries)
    except (OSError, RuntimeError, TimeoutError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(503, "Codex model catalog unavailable") from exc
    if entry is None:
        raise HTTPException(404, f"No visible Codex release for {resolution.model}")
    return "codex/" + entry["slug"]


async def alias_targets(binary_fn) -> dict[str, str]:
    """Preview CLI aliases in one lookup. Dispatch still resolves them afresh."""
    targets = {
        f"claudecode/{alias}": f"claudecode/{family}"
        for alias, family in LATEST_ALIASES["claudecode"].items()
    }
    try:
        async with asyncio.timeout(6):
            entries = await _catalog(binary_fn())
            for alias in LATEST_ALIASES["codex"]:
                if entry := catalog_model(alias, entries):
                    targets[f"codex/{alias}"] = "codex/" + entry["slug"]
    except (OSError, RuntimeError, TimeoutError, KeyError, TypeError, ValueError):
        pass
    return targets
