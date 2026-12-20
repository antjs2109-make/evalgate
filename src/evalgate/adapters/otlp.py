"""OTLP/HTTP JSON span exporter — converts EvalGate spans into OpenTelemetry wire format.

The conversion is pure and deterministic (IDs are SHA-256 derived), so it can
be tested offline. ``OTLPExporter.export`` only performs a network POST when
``EVALGATE_OTLP_ENDPOINT`` is configured.
"""

from __future__ import annotations

import hashlib
import os
from typing import Any

import httpx

from evalgate.adapters.base import AdapterNotConfigured
from evalgate.models import Trace

# Fixed epoch keeps exported timestamps reproducible across runs (2026-12-01T00:00:00Z).
DETERMINISTIC_EPOCH_MS = 1_796_083_200_000


def _hex_id(seed: str, length: int) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:length]


def to_otlp_spans(trace: Trace) -> dict[str, Any]:
    trace_id = _hex_id(f"evalgate:trace:{trace.id}", 32)
    base_ns = DETERMINISTIC_EPOCH_MS * 1_000_000
    spans: list[dict[str, Any]] = []
    for span in trace.spans:
        start_ns = base_ns + int(span.start_ms * 1_000_000)
        end_ns = start_ns + int(max(span.duration_ms, 0.0) * 1_000_000)
        spans.append(
            {
                "traceId": trace_id,
                "spanId": _hex_id(f"evalgate:span:{trace.id}:{span.span_id}", 16),
                "parentSpanId": _hex_id(f"evalgate:span:{trace.id}:{span.parent_id}", 16) if span.parent_id else "",
                "name": span.name,
                "kind": {"agent": 1, "llm": 3, "tool": 3, "retrieval": 3, "guardrail": 5}.get(span.kind, 1),
                "startTimeUnixNano": str(start_ns),
                "endTimeUnixNano": str(end_ns),
                "attributes": [{"key": k, "value": {"stringValue": str(v)}} for k, v in sorted(span.attributes.items())],
            }
        )
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "evalgate-procureops"}},
                        {"key": "evalgate.case_id", "value": {"stringValue": trace.case_id}},
                        {"key": "gen_ai.request.model", "value": {"stringValue": trace.model}},
                    ]
                },
                "scopeSpans": [{"scope": {"name": "evalgate", "version": "0.1.0"}, "spans": spans}],
            }
        ]
    }


class OTLPExporter:
    name = "otlp-http"

    def __init__(self, endpoint: str | None = None, timeout: float = 10.0, client: httpx.Client | None = None) -> None:
        self.endpoint = endpoint or os.environ.get("EVALGATE_OTLP_ENDPOINT") or ""
        self.timeout = timeout
        self._client = client

    def is_configured(self) -> bool:
        return bool(self.endpoint)

    def export(self, trace: Trace) -> dict[str, object]:
        payload = to_otlp_spans(trace)
        if not self.is_configured():
            raise AdapterNotConfigured("set EVALGATE_OTLP_ENDPOINT to export traces over OTLP/HTTP")
        url = f"{self.endpoint.rstrip('/')}/v1/traces"
        headers = {"Content-Type": "application/json"}
        if self._client is not None:
            response = self._client.post(url, json=payload, headers=headers)
        else:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.post(url, json=payload, headers=headers)
        response.raise_for_status()
        return {"exported": True, "endpoint": self.endpoint, "spans": len(trace.spans), "trace_id": trace.id}
