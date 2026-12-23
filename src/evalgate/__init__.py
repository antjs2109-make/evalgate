"""EvalGate — the release gate for business AI agents.

Public SDK surface::

    from evalgate import EvalGate, Trace, ToolCall, Doc, load_policy

    gate = EvalGate()
    result = gate.evaluate_trace(trace)
"""

from __future__ import annotations

from evalgate.models import (
    Doc,
    EvalResult,
    Finding,
    GateResult,
    ReplayRecord,
    RunMetrics,
    RunSummary,
    Scenario,
    Span,
    ToolCall,
    Trace,
)
from evalgate.pipeline import EvalGate
from evalgate.policy import Policy, load_policy

__version__ = "0.1.0"

__all__ = [
    "Doc",
    "EvalGate",
    "EvalResult",
    "Finding",
    "GateResult",
    "Policy",
    "ReplayRecord",
    "RunMetrics",
    "RunSummary",
    "Scenario",
    "Span",
    "ToolCall",
    "Trace",
    "__version__",
    "load_policy",
]
