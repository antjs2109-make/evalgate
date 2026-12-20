"""Protocols every real-service adapter implements."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel

from evalgate.models import Trace


class AdapterNotConfigured(RuntimeError):
    """Raised when a real adapter is used without its key/endpoint/package."""


class Completion(BaseModel):
    text: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    model: str


@runtime_checkable
class LLMProvider(Protocol):
    name: str

    def is_configured(self) -> bool: ...

    def complete(self, prompt: str) -> Completion: ...


@runtime_checkable
class EvalBackend(Protocol):
    name: str

    def score(self, metric: str, output: str, context: str) -> float:
        """Return a 0..1 score for ``metric`` (e.g. ``faithfulness``)."""
        ...


@runtime_checkable
class TraceExporter(Protocol):
    name: str

    def is_configured(self) -> bool: ...

    def export(self, trace: Trace) -> dict[str, object]: ...
