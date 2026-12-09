"""Trace export sends only operational metadata over OTLP/HTTP."""

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from fastapi.testclient import TestClient
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)

from agentbridge import server
from agentbridge.tracing import PROJECT_ID_HEADER

PRIMARY_PROJECT = "01a1f3bd-0000-7000-8000-000000000001"
SECONDARY_PROJECT = "01a1f3bd-0000-7000-8000-000000000002"


def saved_detail(client, request_id):
    for _ in range(100):
        response = client.get("/dashboard/request/" + request_id)
        if response.status_code == 200:
            return response.json()
        assert response.status_code == 404
        time.sleep(0.01)
    raise AssertionError(f"Missing saved request detail for {request_id}")


def test_otlp_chat_trace_and_monitor(monkeypatch, tmp_path):
    batches = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.headers["x-api-key"] is None
            batch = ExportTraceServiceRequest.FromString(
                self.rfile.read(int(self.headers["Content-Length"]))
            )
            batches.append((self.path, batch))
            self.send_response(200)
            self.send_header("Content-Type", "application/x-protobuf")
            self.end_headers()
            self.wfile.write(ExportTraceServiceResponse().SerializeToString())

        def log_message(self, *_):
            pass

    async def fake_provider(payload):
        if payload["messages"][0]["content"] == "secret-case-failure":
            raise RuntimeError("secret-provider-error")
        yield {"choices": [{"delta": {"role": "assistant"}}]}
        yield {"choices": [{"delta": {"content": "secret-response"}}]}
        yield {"usage": {"prompt_tokens": 3, "completion_tokens": 2}, "choices": []}

    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "host.name=secret-resource")
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_HEADERS", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_HEADERS", raising=False)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_COMPRESSION", "none")
    monkeypatch.setattr(server, "_openrouter_stream_chunks", fake_provider)
    payload = {
        "model": "openrouter/deepseek/example",
        "stream": True,
        "messages": [{"role": "user", "content": "secret-prompt"}],
    }

    with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as receiver:
        worker = Thread(target=receiver.serve_forever)
        worker.start()
        origin = f"http://127.0.0.1:{receiver.server_port}"
        monkeypatch.setenv(
            "AGENTBRIDGE_OTLP_PROJECTS",
            json.dumps({
                PRIMARY_PROJECT: origin + "/primary/v1/traces",
                SECONDARY_PROJECT: origin + "/secondary/v1/traces",
            }),
        )
        try:
            monkeypatch.delenv("AGENTBRIDGE_OTLP_ENABLED", raising=False)
            with TestClient(server.app) as client:
                local = client.post("/api/v1/chat/completions", json=payload)
                detail = saved_detail(client, local.headers["X-Request-Id"])
                assert detail["timeline"]["entries"][-1]["outcome"] == "completed"
                assert detail["timeline"]["trace_id"] is None
            assert batches == []

            monkeypatch.setenv("AGENTBRIDGE_OTLP_ENABLED", "true")
            trace_id, parent = "0123456789abcdef" * 2, "1234567890abcdef"
            with TestClient(server.app) as client:
                local = client.post("/api/v1/chat/completions", json=payload)
                local_id = local.headers["X-Request-Id"]
                detail = saved_detail(client, local_id)
                assert detail["timeline"]["entries"][-1]["outcome"] == "completed"
                assert detail["timeline"]["trace_id"] is None

                for project in ("not-a-uuid", "01a1f3bd-0000-7000-8000-000000000003"):
                    rejected = client.post(
                        "/api/v1/chat/completions", json=payload,
                        headers={PROJECT_ID_HEADER: project},
                    )
                    assert rejected.status_code == 400
                    assert "error" in rejected.json()

                response = client.post(
                    "/api/v1/chat/completions",
                    json=payload,
                    headers={
                        PROJECT_ID_HEADER: PRIMARY_PROJECT,
                        "traceparent": f"00-{trace_id}-{parent}-01",
                        "baggage": "value=secret-baggage",
                    },
                )
                request_id = response.headers["X-Request-Id"]
                assert "secret-response" in response.text
                detail = saved_detail(client, request_id)
                assert detail["timeline"]["trace_id"] == trace_id
                assert [row["stage"] for row in detail["timeline"]["entries"]] == [
                    "received", "provider", "first_output", "finished",
                ]

                private = client.post(
                    "/api/v1/chat/completions", json={**payload, "store": False},
                    headers={PROJECT_ID_HEADER: PRIMARY_PROJECT},
                )
                private_id = private.headers["X-Request-Id"]
                assert client.get("/dashboard/request/" + private_id).status_code == 404
                failure = client.post(
                    "/api/v1/chat/completions",
                    json={
                        **payload,
                        "messages": [{"role": "user", "content": "secret-case-failure"}],
                    },
                    headers={PROJECT_ID_HEADER: SECONDARY_PROJECT},
                )
                failure_id = failure.headers["X-Request-Id"]
                detail = saved_detail(client, failure_id)
                assert detail["timeline"]["entries"][-1]["outcome"] == "failed"
        finally:
            receiver.shutdown()
            worker.join()

    routed_spans = {}
    for path, batch in batches:
        for resource in batch.resource_spans:
            for scope in resource.scope_spans:
                routed_spans.setdefault(path, []).extend(scope.spans)
    assert set(routed_spans) == {"/primary/v1/traces", "/secondary/v1/traces"}
    primary = routed_spans["/primary/v1/traces"]
    secondary = routed_spans["/secondary/v1/traces"]
    assert all(request_id.encode() in span.SerializeToString() for span in primary)
    assert all(failure_id.encode() in span.SerializeToString() for span in secondary)
    spans = primary + secondary
    assert len(spans) == 4
    root = next(span for span in spans if span.parent_span_id.hex() == parent)
    assert root.trace_id.hex() == trace_id
    assert [event.name for event in root.events] == ["agentbridge.first_output"]
    assert any(
        span.parent_span_id == root.span_id and span.name == "agentbridge.provider"
        for span in spans
    )
    assert next(item.value.int_value for item in root.attributes
                if item.key == "gen_ai.usage.input_tokens") == 3
    assert any(span.status.code == 2 for span in spans)
    for _, batch in batches:
        serialized = batch.SerializeToString()
        assert b"secret-" not in serialized
        assert private_id.encode() not in serialized
        assert local_id.encode() not in serialized
