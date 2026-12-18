"""Best-effort labels for local requests. Never use these for authorization."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from fastapi import Request

from .config import user_config_dir

_BROKER = re.compile(
    r"(?:[\w-]+\.)*runvault\.([a-zA-Z0-9_-]+?)-agentbridge(?:-(?:app|full|read))?"
)
_LOOKUPS = asyncio.Semaphore(3)


def _output(*args: str) -> str:
    # Only query socket and directory metadata. Do not pass server credentials
    # to the helper or inspect command lines, environment or repository content.
    return subprocess.run(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"},
        timeout=2, check=True, encoding="utf-8", errors="replace",
    ).stdout


def _owner(records: str, connection: str) -> tuple[str, str] | None:
    owners = set()
    pid = command = ""
    for line in records.splitlines():
        if line.startswith("p"):
            pid, command = line[1:], ""
        elif line.startswith("c"):
            command = line[1:]
        elif line == "n" + connection and pid.isdecimal() and command:
            owners.add((pid, command))
    return owners.pop() if len(owners) == 1 else None


def _broker_project(jobs: str, pid: str) -> str | None:
    for row in jobs.splitlines():
        fields = row.split()
        if len(fields) == 3 and fields[0] == pid:
            match = _BROKER.fullmatch(fields[2])
            if match:
                return match[1]
    return None


def _repository(directory: Path) -> str | None:
    if not directory.is_absolute():
        return None
    for root in (directory, *directory.parents):
        marker = root / ".git"
        if marker.is_dir() or marker.is_file():
            return root.name if re.fullmatch(r"[\w.-]{1,100}", root.name) else None
    return None


def _lookup(client: int, server: int, host: str = "127.0.0.1") -> tuple[str, str] | None:
    lsof = "/usr/sbin/lsof" if sys.platform == "darwin" else "/usr/bin/lsof"
    uid = str(os.getuid())
    address = "[::1]" if host == "::1" else host
    connection = f"{address}:{client}->{address}:{server}"
    records = _output(lsof, "-nP", "-w", "-a", "-u", uid, f"-iTCP:{client}",
                      "-sTCP:ESTABLISHED", "-Fpcn")
    owner = _owner(records, connection)
    if not owner:
        return None
    pid, command = owner
    if command == "runvault":
        # Previously installed macOS brokers already have per-project job names.
        if sys.platform == "darwin":
            name = _broker_project(_output("/bin/launchctl", "list"), pid)
            if name:
                return name, "runvault-service"
        return None
    if sys.platform == "darwin":
        cwd = _output(lsof, "-nP", "-w", "-a", "-u", uid, "-p", pid, "-d", "cwd", "-Fpcn")
        lines = cwd.splitlines()
        if len(lines) != 4 or lines[:3] != ["p" + pid, "c" + command, "fcwd"]:
            return None
        directory = Path(lines[3].removeprefix("n"))
    else:
        directory = Path(os.readlink(f"/proc/{pid}/cwd"))
    project = _repository(directory)
    return (project, "repository") if project else None


def template_fingerprint(system: str) -> str | None:
    """Hash a stable introduction, allowing a template to insert today's date."""
    prefix = system[:160]
    if len(prefix.strip()) < 128:
        return None
    prefix = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "YYYY-MM-DD", prefix)
    return hashlib.sha256(prefix.encode()).hexdigest()


def _template_project(system: str, caller: str | None) -> str | None:
    """Only apply manually configured, unambiguous local template rules."""
    path = user_config_dir() / "project-attribution.json"
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 65536:
            return None
        rules = json.loads(path.read_bytes())
        if not isinstance(rules, dict):
            return None
        shared = rules.get("shared_callers", [])
        if caller and (not isinstance(shared, list) or caller not in shared):
            return None
        projects = rules.get("system_prefix_sha256")
        if not isinstance(projects, dict):
            return None
        digest = template_fingerprint(system)
        if not digest:
            return None
        matches = [
            name for name, hashes in projects.items()
            if isinstance(hashes, list) and digest in hashes
        ]
        if len(matches) == 1 and re.fullmatch(r"[\w.-]{1,100}", matches[0]):
            return matches[0]
    except (OSError, ValueError, RecursionError):
        pass
    return None


async def project_metadata(request: Request | None, *, system: str = "") -> dict[str, str]:
    """Prefer caller identity. Local rules can disambiguate known shared tools."""
    if request is None:
        return {}
    project = request.headers.get("x-agentbridge-project", "").strip()
    if project:
        return {"project": project[:100], "project_source": "explicit"}
    client = request.client
    server = request.scope.get("server")
    if (
        not client or not server or client.host not in ("127.0.0.1", "::1")
        or server[0] != client.host
        or any(h in request.headers for h in ("forwarded", "x-forwarded-for", "via"))
    ):
        return {}
    broker = request.headers.get("x-agentbridge-runvault-project", "")
    result = None
    if re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", broker):
        result = broker, "runvault"
    elif sys.platform in {"darwin", "linux"} and client.port and server[1]:
        try:
            # Only limit the queue wait here. Busy hosts can take more than a
            # second to schedule lsof even for a single local connection.
            async with asyncio.timeout(4):
                await _LOOKUPS.acquire()
            try:
                for attempt in range(2):
                    try:
                        result = await asyncio.to_thread(
                            _lookup, client.port, server[1], client.host,
                        )
                        break
                    except (subprocess.TimeoutExpired, subprocess.CalledProcessError):
                        # Recheck the entire socket, never reuse a PID from a
                        # failed lookup. An ambiguous owner is not retryable.
                        if attempt:
                            raise
                        await asyncio.sleep(0.05)
            finally:
                _LOOKUPS.release()
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    if system:
        match = await asyncio.to_thread(_template_project, system, result[0] if result else None)
        if match:
            return {"project": match, "project_source": "system-template"}
    if result:
        return {"project": result[0], "project_source": result[1]}
    return {}
