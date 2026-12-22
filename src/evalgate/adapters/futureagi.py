"""Future AGI adapter (hackathon bonus track: Trace it. Evaluate it. Prove it works.)

Two Future AGI packages are supported and imported lazily so the repo runs
with nothing but the standard offline stack:

* ``fi-instrumentation-otel`` — ``register(project_name=..., project_type=ProjectType.OBSERVE)``
  gives an OpenTelemetry tracer provider; our spans are emitted through it.
* ``ai-evaluation`` — ``from fi.evals import evaluate``; ``evaluate("faithfulness",
  output=..., context=...)`` returns ``.score`` / ``.passed``.

``ai-evaluation`` local metrics need **no API key** (Future AGI docs: 72 local
metrics), so evals activate as soon as the package is installed; tracing still
needs ``fi-instrumentation-otel`` plus the ``FI_API_KEY`` / ``FI_SECRET_KEY``
pair. When neither is present, the caller transparently uses the offline
deterministic evaluators (``OfflineEvalBackend``), which implement the same
metric names and return identical 0..1 scores.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
from typing import Any

from evalgate.adapters.base import AdapterNotConfigured
from evalgate.adapters.offline import OfflineEvalBackend
from evalgate.models import Trace


class FutureAGIAdapter:
    name = "futureagi"

    def __init__(self, fallback: OfflineEvalBackend | None = None) -> None:
        self.fallback = fallback or OfflineEvalBackend()
        self._tracer_provider: Any | None = None

    # -- capability detection -------------------------------------------------
    @staticmethod
    def _spec_exists(name: str) -> bool:
        try:
            return importlib.util.find_spec(name) is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            return False

    @classmethod
    def packages(cls) -> dict[str, bool]:
        return {
            "fi_instrumentation": cls._spec_exists("fi_instrumentation"),
            "ai_evaluation": cls._spec_exists("fi.evals") or cls._spec_exists("ai_evaluation"),
        }

    @staticmethod
    def has_credentials() -> bool:
        return bool(os.environ.get("FI_API_KEY") and os.environ.get("FI_SECRET_KEY"))

    # Future AGI metric names differ slightly from our shorthand.
    METRIC_ALIASES: dict[str, str] = {"hallucination": "hallucination_score"}

    def evals_available(self) -> bool:
        """``ai-evaluation`` installed → its keyless local engine can score outputs."""
        return self.packages()["ai_evaluation"]

    def tracing_available(self) -> bool:
        return self.has_credentials() and self.packages()["fi_instrumentation"]

    def available(self) -> bool:
        """Full live mode: Future AGI tracing + evals with FI credentials."""
        pkgs = self.packages()
        return self.has_credentials() and pkgs["fi_instrumentation"] and pkgs["ai_evaluation"]

    def status(self) -> dict[str, Any]:
        pkgs = self.packages()
        if self.available():
            mode = "futureagi"
        elif self.evals_available():
            mode = "futureagi-local-evals"
        else:
            mode = "offline-fallback"
        return {
            "name": self.name,
            "packages": pkgs,
            "credentials": self.has_credentials(),
            "evals_available": self.evals_available(),
            "tracing_available": self.tracing_available(),
            "available": self.available(),
            "mode": mode,
        }

    # -- tracing --------------------------------------------------------------
    def register_tracing(self, project_name: str = "evalgate-procureops") -> Any:
        """Register a Future AGI OBSERVE tracer provider (real call; needs the package + keys)."""
        if not self.tracing_available():
            raise AdapterNotConfigured(
                "Future AGI tracing needs `pip install fi-instrumentation-otel` and FI_API_KEY/FI_SECRET_KEY"
            )
        fi_instrumentation = importlib.import_module("fi_instrumentation")
        fi_types = importlib.import_module("fi_instrumentation.fi_types")
        provider = fi_instrumentation.register(
            project_name=project_name,
            project_type=fi_types.ProjectType.OBSERVE,
        )
        self._tracer_provider = provider
        return provider

    def shutdown(self) -> None:
        if self._tracer_provider is not None and hasattr(self._tracer_provider, "shutdown"):
            self._tracer_provider.shutdown()
        self._tracer_provider = None

    # -- evals ----------------------------------------------------------------
    def evaluate(
        self, metric: str, output: str, context: str, *, query: str | None = None
    ) -> tuple[float, bool, str]:
        """Return (score, passed, backend_used). Falls back to the offline evaluator.

        Future AGI's ``ai-evaluation`` package runs its local metrics without an API
        key, so evals activate as soon as the package is importable. ``query`` is
        forwarded for metrics that need the original request (``answer_relevancy``).
        """
        if self.evals_available():
            try:
                fi_evals = importlib.import_module("fi.evals")
                f_name = self.METRIC_ALIASES.get(metric, metric)
                kwargs: dict[str, Any] = {"output": output, "context": context}
                if query is not None:
                    kwargs["query"] = query
                result = fi_evals.evaluate(f_name, **kwargs)
                score = float(getattr(result, "score", 0.0))
                passed = bool(getattr(result, "passed", score >= 0.5))
                backend = "futureagi" if self.has_credentials() else "futureagi-local"
                return score, passed, backend
            except Exception:  # pragma: no cover - only when live SDK errors
                pass
        score = self.fallback.score(metric, output, context)
        threshold = 0.95 if metric in {"faithfulness", "groundedness"} else 0.5
        return score, score >= threshold, "offline"

    # -- trace conversion -----------------------------------------------------
    def trace_to_dict(self, trace: Trace) -> dict[str, Any]:
        """Portable representation matching the span names we would ship to Future AGI."""
        return {
            "project": "evalgate-procureops",
            "trace_id": trace.id,
            "case_id": trace.case_id,
            "answer": trace.answer,
            "spans": [
                {
                    "name": s.name,
                    "kind": s.kind,
                    "start_ms": s.start_ms,
                    "duration_ms": s.duration_ms,
                    "attributes": s.attributes,
                }
                for s in trace.spans
            ],
        }
