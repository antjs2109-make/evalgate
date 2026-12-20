"""Clean separation between the offline deterministic core and real services.

- ``offline``   — deterministic providers used when nothing is configured (default)
- ``llm_api``   — OpenAI-compatible chat completions adapter (env-gated)
- ``futureagi`` — Future AGI tracing (``fi-instrumentation-otel``) + evals (``ai-evaluation``) adapter
- ``otlp``      — OTLP/HTTP JSON span exporter (env-gated)
"""

from evalgate.adapters.base import AdapterNotConfigured, Completion, EvalBackend, LLMProvider, TraceExporter
from evalgate.adapters.futureagi import FutureAGIAdapter
from evalgate.adapters.llm_api import OpenAICompatibleProvider
from evalgate.adapters.offline import OfflineEvalBackend, OfflineLLM
from evalgate.adapters.otlp import OTLPExporter, to_otlp_spans

__all__ = [
    "AdapterNotConfigured",
    "Completion",
    "EvalBackend",
    "FutureAGIAdapter",
    "LLMProvider",
    "OTLPExporter",
    "OfflineEvalBackend",
    "OfflineLLM",
    "OpenAICompatibleProvider",
    "TraceExporter",
    "to_otlp_spans",
]
