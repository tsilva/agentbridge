"""Automatic local attribution must never be required for a request."""

import asyncio
import json
import subprocess

import pytest
from fastapi import Request

from agentbridge import attribution


def request(headers=None, host="127.0.0.1"):
    return Request({
        "type": "http",
        "client": (host, 4567),
        "server": ("127.0.0.1", 8082),
        "headers": [(k.encode(), v.encode()) for k, v in (headers or {}).items()],
    })


async def test_caller_and_broker_labels_precede_process_lookup(monkeypatch):
    monkeypatch.setattr(attribution, "_lookup", lambda *_: pytest.fail("unexpected lookup"))
    headers = {"x-agentbridge-runvault-project": "example-app"}
    assert await attribution.project_metadata(request(headers)) == {
        "project": "example-app", "project_source": "runvault",
    }
    assert await attribution.project_metadata(request(headers, "192.0.2.1")) == {}
    headers["x-agentbridge-project"] = "  explicit  "
    assert await attribution.project_metadata(request(headers)) == {
        "project": "explicit", "project_source": "explicit",
    }
    assert await attribution.project_metadata(request({"via": "proxy"})) == {}
    assert await attribution.project_metadata(None) == {}


async def test_repository_lookup_uses_client_end_of_connection(monkeypatch, tmp_path):
    repo = tmp_path / "example"
    (repo / "src").mkdir(parents=True)
    (repo / ".git").touch()
    monkeypatch.setattr(attribution.sys, "platform", "darwin")
    records = iter([
        "p31\ncbridge\nn127.0.0.1:8082->127.0.0.1:4567\n"
        "p47\ncpython\nn127.0.0.1:4567->127.0.0.1:8082\n",
        f"p47\ncpython\nfcwd\nn{repo}/src\n",
    ])
    monkeypatch.setattr(attribution, "_output", lambda *_: next(records))
    assert await attribution.project_metadata(request()) == {
        "project": "example", "project_source": "repository",
    }


@pytest.mark.parametrize("suffix", ["", "-full", "-app", "-read"])
def test_matches_only_the_owning_runvault_service(monkeypatch, suffix):
    monkeypatch.setattr(attribution.sys, "platform", "darwin")
    records = iter([
        "p47\ncrunvault\nn127.0.0.1:4567->127.0.0.1:8082\n",
        "45 0 com.tsilva.runvault.other-agentbridge\n"
        f"47 0 com.tsilva.runvault.example-app-agentbridge{suffix}\n",
    ])
    monkeypatch.setattr(attribution, "_output", lambda *_: next(records))
    assert attribution._lookup(4567, 8082) == ("example-app", "runvault-service")


async def test_ambiguous_missing_or_timed_out_lookup_does_not_label(monkeypatch):
    connection = "127.0.0.1:4567->127.0.0.1:8082"
    assert attribution._owner(f"p2\ncx\nn{connection}\np3\ncy\nn{connection}", connection) is None
    assert attribution._broker_project("47 0 unrelated-agentbridge", "47") is None

    def timeout(*_):
        raise subprocess.TimeoutExpired("lsof", 0.4)

    monkeypatch.setattr(attribution, "_output", timeout)
    assert await attribution.project_metadata(request()) == {}


def configure_rules(tmp_path, monkeypatch, system):
    monkeypatch.setenv("AGENTBRIDGE_CONFIG_DIR", str(tmp_path))
    config = tmp_path / "project-attribution.json"
    rules = {
        "shared_callers": ["relay"],
        "system_prefix_sha256": {"documents": [attribution.template_fingerprint(system)]},
    }
    config.write_text(json.dumps(rules))
    return config, rules


async def test_templates_only_fill_unknown_or_shared_local_callers(tmp_path, monkeypatch):
    system = "Classify each item as of 2026-01-02. " + "Detailed instructions. " * 10
    config, rules = configure_rules(tmp_path, monkeypatch, system)
    other_day = system.replace("2026-01-02", "2026-05-01")
    monkeypatch.setattr(attribution, "_lookup", lambda *_: None)
    matched = {"project": "documents", "project_source": "system-template"}
    relay = request({"x-agentbridge-runvault-project": "relay"})
    assert await attribution.project_metadata(request(), system=other_day) == matched
    assert await attribution.project_metadata(relay, system=other_day) == matched
    assert await attribution.project_metadata(relay, system="unrelated") == {
        "project": "relay", "project_source": "runvault",
    }
    assert await attribution.project_metadata(request(host="192.0.2.1"), system=system) == {}
    assert await attribution.project_metadata(request({"via": "relay"}), system=system) == {}
    explicit = request({"x-agentbridge-project": "relay"})
    assert (await attribution.project_metadata(explicit, system=system))["project"] == "relay"
    monkeypatch.setattr(attribution, "_lookup", lambda *_: ("known", "repository"))
    assert (await attribution.project_metadata(request(), system=system))["project"] == "known"
    monkeypatch.setattr(attribution, "_lookup", lambda *_: ("relay", "runvault-service"))
    assert await attribution.project_metadata(request(), system=system) == matched
    rules["system_prefix_sha256"]["other"] = rules["system_prefix_sha256"]["documents"]
    config.write_text(json.dumps(rules))
    assert (await attribution.project_metadata(relay, system=system))["project"] == "relay"
    config.write_text("{")
    assert (await attribution.project_metadata(relay, system=system))["project"] == "relay"


async def test_concurrent_requests_wait_for_attribution(monkeypatch):
    monkeypatch.setattr(attribution, "_LOOKUPS", asyncio.Semaphore(3))
    monkeypatch.setattr(attribution, "_lookup", lambda port, *_: (str(port), "repository"))
    requests = [request() for _ in range(12)]
    for i, req in enumerate(requests):
        req.scope["client"] = ("127.0.0.1", 5000 + i)
    results = await asyncio.gather(*(attribution.project_metadata(req) for req in requests))
    assert [r["project"] for r in results] == [str(5000 + i) for i in range(12)]


async def test_ipv6_socket_owner(monkeypatch, tmp_path):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(attribution.sys, "platform", "darwin")
    records = iter([
        "p42\ncpython\nn[::1]:4567->[::1]:8082\n",
        f"p42\ncpython\nfcwd\nn{tmp_path}\n",
    ])
    monkeypatch.setattr(attribution, "_output", lambda *_: next(records))
    req = request(host="::1")
    req.scope["server"] = ("::1", 8082)
    assert (await attribution.project_metadata(req))["project"] == tmp_path.name


async def test_slow_cwd_lookup_rechecks_socket_before_using_repository(monkeypatch, tmp_path):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(attribution.sys, "platform", "darwin")
    calls = []

    def output(*args):
        calls.append(args)
        if len(calls) == 2:
            raise subprocess.TimeoutExpired("lsof", 2)
        if "-d" in args:
            return f"p42\ncpython\nfcwd\nn{tmp_path}\n"
        return "p42\ncpython\nn127.0.0.1:4567->127.0.0.1:8082\n"

    monkeypatch.setattr(attribution, "_output", output)
    assert await attribution.project_metadata(request()) == {
        "project": tmp_path.name, "project_source": "repository",
    }
    assert len(calls) == 4 and calls[:2] == calls[2:]


async def test_retry_cannot_assign_previous_owner_after_socket_disappears(monkeypatch):
    records = iter(["p23\ncpython\nn127.0.0.1:4567->127.0.0.1:8082\n",
                    subprocess.CalledProcessError(1, "lsof"), ""])

    def output(*args):
        value = next(records)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(attribution.sys, "platform", "darwin")
    monkeypatch.setattr(attribution, "_output", output)
    assert await attribution.project_metadata(request()) == {}
