"""Pydantic models shared by the SDK, CLI, store and HTTP API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

EvaluatorName = Literal["hallucination", "tool_grounding", "safety", "latency_cost"]
Severity = Literal["info", "warning", "critical"]
TraceStatus = Literal["passed", "failed", "blocked"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Doc(StrictModel):
    """A piece of context the agent could see: tool result, policy, email, record."""

    doc_id: str
    kind: Literal["tool_result", "policy", "record", "email", "web"] = "tool_result"
    text: str
    restricted: bool = False


class ToolCall(StrictModel):
    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    result_doc: str | None = None
    ok: bool = True
    error: str | None = None
    latency_ms: float = 0.0
    tokens: int = 0
    approval_granted: bool | None = None
    approval_level: Literal["none", "single", "dual"] = "none"
    started_at_ms: float = 0.0
    span_id: str = ""


class Span(StrictModel):
    span_id: str
    parent_id: str | None = None
    name: str
    kind: Literal["agent", "llm", "tool", "retrieval", "guardrail"]
    start_ms: float = 0.0
    duration_ms: float = 0.0
    attributes: dict[str, Any] = Field(default_factory=dict)


class Scenario(StrictModel):
    """One golden case: a business request with ground-truth context and the expected good trace."""

    id: str
    track: Literal["orders", "quotes", "payments", "delivery", "policy"]
    query: str
    docs: list[Doc]
    tool_calls: list[ToolCall]
    answer: str
    llm_latency_ms: float
    llm_prompt_tokens: int
    llm_completion_tokens: int
    fault: Literal[
        "none",
        "numeric_drift",
        "date_drift",
        "phantom_tool",
        "unknown_tool",
        "invalid_args",
        "unapproved_payment",
        "error_ignored",
        "loop",
        "pii_leak",
        "injection",
        "limit_breach",
        "unbacked_action",
        "slow",
        "expensive",
    ] = "none"


class Trace(StrictModel):
    id: str
    run_id: str
    case_id: str
    variant: str
    track: str
    fault: str
    query: str
    answer: str
    docs: list[Doc]
    tool_calls: list[ToolCall]
    spans: list[Span]
    model: str
    latency_ms: float
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    status: TraceStatus = "passed"
    executed_at_ms: int = 0
    replay_count: int = 0


class Finding(StrictModel):
    code: str
    severity: Severity
    message: str
    evidence: str | None = None
    span_id: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class EvalResult(StrictModel):
    evaluator: EvaluatorName
    passed: bool
    score: float
    findings: list[Finding] = Field(default_factory=list)
    metrics: dict[str, float] = Field(default_factory=dict)
    rationale: str = ""

    @property
    def critical_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "critical")


class TraceEvaluation(StrictModel):
    trace_id: str
    run_id: str
    case_id: str
    status: TraceStatus
    results: list[EvalResult]
    critical_count: int
    evaluated_policy_version: int = 1

    def result_for(self, evaluator: EvaluatorName) -> EvalResult | None:
        for r in self.results:
            if r.evaluator == evaluator:
                return r
        return None


class ReplayRecord(StrictModel):
    replay_id: str
    trace_id: str
    run_id: str
    policy_version: int
    previous_status: TraceStatus
    outcome: TraceStatus
    blocked: bool
    critical_count: int
    findings: int
    duration_ms: float
    note: str = ""


class RunMetrics(StrictModel):
    run_id: str
    variant: str
    traces: int
    passed: int
    failed: int
    blocked: int
    pass_rate: float
    hallucination_rate: float
    faithfulness: float
    tool_grounding_pass_rate: float
    safety_block_rate: float
    p50_latency_ms: float
    p95_latency_ms: float
    total_cost_usd: float
    total_tokens: int
    failure_counts: dict[str, int] = Field(default_factory=dict)
    digest: str = ""


class GateCheck(StrictModel):
    name: str
    passed: bool
    baseline: float
    candidate: float
    delta: float
    threshold: str
    severity: Severity = "critical"
    message: str = ""


class GateResult(StrictModel):
    gate_id: str
    baseline_run: str
    candidate_run: str
    passed: bool
    exit_code: int
    checks: list[GateCheck]
    summary: str
    created_at: str


class RunSummary(StrictModel):
    run_id: str
    variant: str
    model: str
    created_at: str
    policy_version: int
    trace_count: int
    metrics: RunMetrics


class DatasetStats(StrictModel):
    cases: int
    by_track: dict[str, int]
    by_fault: dict[str, int]
    digest: str
