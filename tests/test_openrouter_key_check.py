"""The read-only gateway preflight uses its own proxied credential, never a caller key."""

import httpx
import pytest
from fastapi.testclient import TestClient

from agentbridge import server


@pytest.fixture
def key_client(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTBRIDGE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-gateway-secret")
    monkeypatch.setattr(server, "load_user_env", lambda **_kwargs: None)
    return TestClient(server.app)


def test_current_key_route_is_available_and_uses_only_gateway_auth(key_client, monkeypatch):
    seen = []
    expected = {"data": {"label": "synthetic", "is_management_key": False, "usage": 0}}

    def upstream(request):
        seen.append(request)
        return httpx.Response(200, json=expected)

    monkeypatch.setattr(server, "_openrouter_transport_kwargs", lambda: {
        "transport": httpx.MockTransport(upstream),
    })
    response = key_client.get("/api/v1/openrouter/key", headers={
        "Authorization": "Bearer synthetic-caller-must-not-reach-upstream",
    })
    assert response.status_code == 200
    assert response.json() == expected
    assert len(seen) == 1
    assert seen[0].method == "GET"
    assert str(seen[0].url) == "https://openrouter.ai/api/v1/key"
    assert seen[0].headers["Authorization"] == "Bearer synthetic-gateway-secret"
    assert seen[0].content == b""


@pytest.mark.parametrize("path", ["keys", "keys/synthetic-hash", "auth/keys", "keyevil"])
def test_key_management_routes_remain_unavailable(key_client, monkeypatch, path):
    def unexpected(_request):
        pytest.fail("Management request must not leave the gateway")

    monkeypatch.setattr(server, "_openrouter_transport_kwargs", lambda: {
        "transport": httpx.MockTransport(unexpected),
    })
    assert key_client.get("/api/v1/openrouter/" + path).status_code == 404


@pytest.mark.parametrize("status", [401, 403, 500])
def test_key_preflight_errors_withhold_reflected_secrets(key_client, monkeypatch, status):
    transport = httpx.MockTransport(lambda _request: httpx.Response(status, json={
        "error": {"message": "synthetic-gateway-secret private-provider-detail"},
    }))
    monkeypatch.setattr(server, "_openrouter_transport_kwargs", lambda: {"transport": transport})
    response = key_client.get("/api/v1/openrouter/key")
    assert response.status_code == status
    assert "synthetic-gateway-secret" not in response.text
    assert "private-provider-detail" not in response.text
