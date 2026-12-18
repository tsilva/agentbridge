"""Metadata-only request timelines and optional OpenTelemetry export."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import HTTPException

if TYPE_CHECKING:
    from fastapi import Request
    from opentelemetry.sdk.trace import TracerProvider

Outcome = Literal["completed", "failed", "timeout", "cancelled"]
_MODEL_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,159}")
PROJECT_ID_HEADER = "X-LangSmith-Project-Id"


def failure_outcome(exc: BaseException) -> Outcome:
    if isinstance(exc, (asyncio.CancelledError, GeneratorExit)):
        return "cancelled"
    if isinstance(exc, TimeoutError) or getattr(exc, "status_code", None) == 504:
        return "timeout"
    return "failed"


def _project_endpoints() -> dict[UUID, str]:
    routes = json.loads(os.getenv("AGENTBRIDGE_OTLP_PROJECTS", "{}"))
    if not isinstance(routes, dict) or not routes:
        raise ValueError("Expected a project-to-endpoint map")

    endpoints = {}
    for raw_id, endpoint in routes.items():
        project_id = UUID(raw_id)
        if not isinstance(endpoint, str):
            raise ValueError("Expected an OTLP endpoint")
        url = urlsplit(endpoint)
        secure = url.scheme == "https" or (
            url.scheme == "http" and url.hostname in {"127.0.0.1", "::1", "localhost"}
        )
        if (
            not secure or not url.hostname or not url.path.endswith("/v1/traces")
            or url.username is not None or url.password is not None or url.query or url.fragment
        ):
            raise ValueError("Invalid trace endpoint")
        if project_id in endpoints or endpoint in endpoints.values():
            raise ValueError("Each project needs a distinct trace endpoint")
        endpoints[project_id] = endpoint
    return endpoints


def create_trace_providers() -> dict[UUID, TracerProvider]:
    """Keep a separate batch and private SDK provider for each approved route."""
    if os.getenv("AGENTBRIDGE_OTLP_ENABLED", "").strip().lower() != "true":
        return {}

    providers = {}
    try:
        endpoints = _project_endpoints()
        # Destination credentials and routing headers belong to the receiver or broker.
        if (
            os.getenv("OTEL_EXPORTER_OTLP_HEADERS")
            or os.getenv("OTEL_EXPORTER_OTLP_TRACES_HEADERS")
        ):
            raise ValueError("Shared OTLP headers are incompatible with per-project routing")
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.sdk.trace.sampling import ALWAYS_ON, ParentBased

        for project_id, endpoint in endpoints.items():
            # Resource detectors can add host, process and environment data.
            provider = TracerProvider(
                resource=Resource({"service.name": "agentbridge"}),
                sampler=ParentBased(ALWAYS_ON),
                shutdown_on_exit=False,
            )
            providers[project_id] = provider
            provider.add_span_processor(BatchSpanProcessor(
                OTLPSpanExporter(endpoint=endpoint),
                max_queue_size=512, max_export_batch_size=128, schedule_delay_millis=1000,
            ))
        return providers
    except Exception:
        for provider in providers.values():
            provider.shutdown()
        logging.getLogger(__name__).warning(
            "OTLP export disabled: check AGENTBRIDGE_OTLP_PROJECTS and remove shared OTLP headers"
        )
        return {}


def _select_trace_provider(request: Request) -> TracerProvider | None:
    project_ids = request.headers.getlist(PROJECT_ID_HEADER)
    if not project_ids:
        return None
    try:
        if len(project_ids) != 1:
            raise ValueError("Expected one project ID")
        project_id = UUID(project_ids[0])
    except ValueError:
        raise HTTPException(400, f"{PROJECT_ID_HEADER} must contain one UUID") from None
    provider = getattr(request.app.state, "trace_providers", {}).get(project_id)
    if provider is None:
        raise HTTPException(400, "LangSmith project ID is not configured for trace export")
    return provider


@dataclass
class Stage:
    name: str
    offset: int
    end: int | None = None
    outcome: Outcome | None = None

    def close(self, end: int, outcome: Outcome) -> None:
        self.end = end
        self.outcome = outcome


class RequestTrace:
    """Collect timings with a monotonic clock and export only allowlisted fields."""

    def __init__(
        self,
        operation: Literal["chat", "invoke_agent"],
        request_id: str,
        provider: str,
        model: str,
        http_request: Request | None = None,
        *,
        stream: bool = False,
        export: bool = True,
    ):
        self.operation = operation
        self.request_id = request_id
        self.provider = provider
        self.model = model if _MODEL_ID.fullmatch(model) else None
        # Local dashboard metadata only. Never include these labels in exported spans.
        self.dashboard: dict = {}
        if http_request is not None:
            operation_label = http_request.headers.get("x-agentbridge-operation", "").strip()
            if operation_label:
                self.dashboard["operation"] = operation_label[:100]
        self.stream = stream
        self.started = time.monotonic_ns()
        self.started_at = time.time_ns()
        self.stages: list[Stage] = []
        self.phase: Stage | None = None
        self.first_output: int | None = None
        self.end: int | None = None
        self.outcome: Outcome | None = None
        self.trace_id: str | None = None
        self.tracer = None
        self.root = None

        if export and http_request is not None:
            sdk = _select_trace_provider(http_request)
            if sdk is not None:
                from opentelemetry.trace import SpanKind
                from opentelemetry.trace.propagation.tracecontext import (
                    TraceContextTextMapPropagator,
                )

                self.tracer = sdk.get_tracer("agentbridge")
                parent = TraceContextTextMapPropagator().extract({
                    "traceparent": http_request.headers.get("traceparent", ""),
                })
                self.root = self.tracer.start_span(
                    "AgentBridge " + operation, context=parent, kind=SpanKind.SERVER,
                    start_time=self.started_at,
                )
                if self.root.is_recording():
                    self.trace_id = f"{self.root.get_span_context().trace_id:032x}"

    def elapsed(self) -> int:
        return time.monotonic_ns() - self.started

    def start_stage(self, name: str) -> Stage:
        stage = Stage(name, self.elapsed())
        self.stages.append(stage)
        return stage

    def advance(self, name: str) -> None:
        self.end_phase()
        self.phase = self.start_stage(name)

    def end_phase(self) -> None:
        if self.phase is not None:
            self.phase.close(self.elapsed(), "completed")
            self.phase = None

    def output_started(self) -> None:
        if self.first_output is None:
            self.first_output = self.elapsed()

    def snapshot(self) -> dict:
        rows = [{"stage": "received", "offset_ms": 0}]
        for step in self.stages:
            row = {"stage": step.name, "offset_ms": step.offset // 1_000_000}
            if step.end is not None:
                row["duration_ms"] = (step.end - step.offset) // 1_000_000
                row["outcome"] = step.outcome
            rows.append(row)
        if self.first_output is not None:
            rows.append({"stage": "first_output", "offset_ms": self.first_output // 1_000_000})
        if self.end is not None:
            rows.append({
                "stage": "finished", "offset_ms": self.end // 1_000_000, "outcome": self.outcome,
            })
        rows.sort(key=lambda row: row["offset_ms"])
        return {"entries": rows, "trace_id": self.trace_id}

    def finish(
        self, outcome: Outcome, *, input_tokens: int | None = None,
        output_tokens: int | None = None, cached_tokens: int | None = None,
    ) -> None:
        if self.end is not None:
            return
        self.end = self.elapsed()
        self.outcome = outcome
        for stage in self.stages:
            if stage.end is None:
                stage.close(self.end, outcome)

        if self.root is None:
            return
        from opentelemetry.trace import Status, StatusCode, set_span_in_context

        attributes = {"agentbridge.request_id": self.request_id}
        gen_ai = {
            "gen_ai.operation.name": self.operation,
            "gen_ai.provider.name": self.provider,
            "gen_ai.request.stream": self.stream,
        }
        if self.model is not None:
            gen_ai["gen_ai.request.model"] = self.model
        for key, value in (
            ("input_tokens", input_tokens),
            ("output_tokens", output_tokens),
            ("cache_read.input_tokens", cached_tokens),
        ):
            if type(value) is int and 0 <= value < 2**63:
                gen_ai["gen_ai.usage." + key] = value
        self.root.set_attributes({**attributes, **gen_ai, "agentbridge.outcome": outcome})
        if outcome in {"failed", "timeout"}:
            self.root.set_status(Status(StatusCode.ERROR))
        if self.first_output is not None:
            self.root.add_event(
                "agentbridge.first_output", timestamp=self.started_at + self.first_output,
            )
        if self.root.is_recording():
            context = set_span_in_context(self.root)
            for stage in self.stages:
                span_attributes = {**attributes, "agentbridge.outcome": stage.outcome}
                if stage.name == "provider":
                    span_attributes.update(gen_ai)
                if stage.name == "tool_callback":
                    span_attributes["gen_ai.operation.name"] = "execute_tool"
                span = self.tracer.start_span(
                    "agentbridge." + stage.name, context=context,
                    attributes=span_attributes, start_time=self.started_at + stage.offset,
                )
                if stage.outcome in {"failed", "timeout"}:
                    span.set_status(Status(StatusCode.ERROR))
                span.end(end_time=self.started_at + stage.end)
        self.root.end(end_time=self.started_at + self.end)
