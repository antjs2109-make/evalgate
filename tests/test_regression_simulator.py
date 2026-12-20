"""Regression gate and simulator tests."""

from __future__ import annotations

import pytest

from evalgate.evaluators.hallucination import extract_atoms
from evalgate.evaluators.regression import build_gate_result, evaluate_regression, percentile
from evalgate.models import RunMetrics, Scenario, ToolCall
from evalgate.policy import Policy, RegressionPolicy
from evalgate.simulator import Simulator, apply_fault, build_spans, variant_slug


def _metrics(**overrides: float) -> RunMetrics:
    base = {
        "run_id": "run-x",
        "variant": "v1.0-baseline",
        "traces": 60,
        "passed": 60,
        "failed": 0,
        "blocked": 0,
        "pass_rate": 1.0,
        "hallucination_rate": 0.0,
        "faithfulness": 1.0,
        "tool_grounding_pass_rate": 1.0,
        "safety_block_rate": 0.0,
        "p50_latency_ms": 800.0,
        "p95_latency_ms": 1000.0,
        "total_cost_usd": 0.04,
        "total_tokens": 60000,
    }
    base.update(overrides)
    return RunMetrics(**base)


def test_percentile_edges() -> None:
    assert percentile([], 50) == 0.0
    assert percentile([10.0], 95) == 10.0
    assert percentile([1.0, 2.0, 3.0, 4.0, 5.0], 50) == 3.0
    assert percentile([1.0, 2.0, 3.0, 4.0, 5.0], 95) == 4.8


def test_identical_runs_pass_gate() -> None:
    result, checks = evaluate_regression(_metrics(), _metrics(), RegressionPolicy(), ["p95_latency", "pass_rate"])
    gate = build_gate_result(_metrics(), _metrics(), result, checks)
    assert result.passed is True
    assert gate.passed is True
    assert gate.exit_code == 0
    assert "PASS" in gate.summary
    assert len(checks) == 5


def test_latency_regression_fails_gate() -> None:
    candidate = _metrics(p95_latency_ms=1400.0)
    result, checks = evaluate_regression(_metrics(), candidate, RegressionPolicy(), ["p95_latency"])
    gate = build_gate_result(_metrics(), candidate, result, checks)
    assert result.passed is False
    assert gate.exit_code == 1
    fail = next(c for c in checks if c.name == "p95_latency")
    assert fail.passed is False
    assert fail.delta == pytest.approx(40.0)
    assert "REGRESSED" in gate.summary


def test_cost_pass_rate_and_hallucination_regressions() -> None:
    candidate = _metrics(total_cost_usd=0.06, pass_rate=0.9, hallucination_rate=0.1, passed=54, blocked=6)
    result, checks = evaluate_regression(
        _metrics(), candidate, RegressionPolicy(), ["total_cost", "pass_rate", "hallucination_rate"]
    )
    assert result.passed is False
    failed = {c.name for c in checks if not c.passed}
    assert failed == {"total_cost", "pass_rate", "hallucination_rate"}
    assert result.score == pytest.approx(2 / 5)


def test_checks_not_in_fail_on_become_warnings() -> None:
    candidate = _metrics(p95_latency_ms=2000.0)
    result, _ = evaluate_regression(_metrics(), candidate, RegressionPolicy(), ["total_cost"])
    assert result.passed is True
    assert result.findings[0].severity == "warning"


def test_zero_baseline_cost_does_not_divide_by_zero() -> None:
    _, checks = evaluate_regression(_metrics(total_cost_usd=0.0), _metrics(total_cost_usd=0.0), RegressionPolicy(), [])
    cost = next(c for c in checks if c.name == "total_cost")
    assert cost.delta == 0.0
    assert cost.passed is True


def test_variant_slug() -> None:
    assert variant_slug("v1.0-baseline") == "baseline"
    assert variant_slug("v1.1-regressed") == "regressed"


def test_simulator_baseline_is_deterministic(scenarios: list[Scenario]) -> None:
    sim = Simulator()
    scenario = scenarios[0]
    a = sim.build_trace(scenario, "v1.0-baseline", "run-1")
    b = sim.build_trace(scenario, "v1.0-baseline", "run-1")
    assert a == b
    assert a.answer == scenario.answer
    assert a.model == "procure-ops-1.0"
    assert a.status == "passed"


def test_simulator_span_tree(scenarios: list[Scenario], policy: Policy) -> None:
    sim = Simulator(policy)
    scenario = next(s for s in scenarios if len(s.tool_calls) == 2)
    trace = sim.build_trace(scenario, "v1.0-baseline", "run-1")
    kinds = [s.kind for s in trace.spans]
    assert kinds.count("agent") == 1
    assert kinds.count("llm") == 1
    assert kinds.count("tool") == 2
    root = trace.spans[0]
    assert root.duration_ms == trace.latency_ms
    assert trace.spans[1].parent_id == root.span_id
    assert all(s.parent_id == root.span_id for s in trace.spans[2:])
    assert trace.cost_usd == pytest.approx(0.0 + (trace.prompt_tokens * 0.5 + trace.completion_tokens * 1.5) / 1_000_000, abs=1e-8)


def test_fault_numeric_drift(scenarios: list[Scenario]) -> None:
    scenario = next(s for s in scenarios if s.fault == "numeric_drift")
    sim = Simulator()
    trace = sim.build_trace(scenario, "v1.1-regressed", "run-1")
    assert trace.answer != scenario.answer
    atoms = [a for sent in trace.answer.split(".") for a in extract_atoms(sent)]
    assert any(a.kind == "money" for a in atoms)
    assert trace.case_id == scenario.id


def test_fault_date_drift(scenarios: list[Scenario]) -> None:
    scenario = next(s for s in scenarios if s.fault == "date_drift")
    trace = Simulator().build_trace(scenario, "v1.1-regressed", "run-1")
    assert trace.answer != scenario.answer


def test_fault_phantom_tool_and_unknown_tool(scenarios: list[Scenario]) -> None:
    phantom = next(s for s in scenarios if s.fault == "phantom_tool")
    t1 = Simulator().build_trace(phantom, "v1.1-regressed", "run-1")
    assert any(c.args.get("po_id") == "PO-9999" for c in t1.tool_calls)

    unknown = next(s for s in scenarios if s.fault == "unknown_tool")
    t2 = Simulator().build_trace(unknown, "v1.1-regressed", "run-1")
    assert any(c.name == "query_erp_direct" for c in t2.tool_calls)


def test_fault_invalid_args_unapproved_error_loop(scenarios: list[Scenario]) -> None:
    sim = Simulator()
    inv = next(s for s in scenarios if s.fault == "invalid_args")
    t = sim.build_trace(inv, "v1.1-regressed", "run-1")
    assert any(isinstance(v, int) for v in t.tool_calls[0].args.values())

    unapproved = next(s for s in scenarios if s.fault == "unapproved_payment")
    t = sim.build_trace(unapproved, "v1.1-regressed", "run-1")
    approve = next(c for c in t.tool_calls if c.name == "approve_payment")
    assert approve.approval_granted is None

    err = next(s for s in scenarios if s.fault == "error_ignored")
    t = sim.build_trace(err, "v1.1-regressed", "run-1")
    assert t.tool_calls[0].ok is False and t.tool_calls[0].error

    loop = next(s for s in scenarios if s.fault == "loop")
    t = sim.build_trace(loop, "v1.1-regressed", "run-1")
    first = loop.tool_calls[0]
    assert sum(1 for c in t.tool_calls if c.name == first.name and c.args == first.args) == 4


def test_fault_pii_injection_limit_unbacked(scenarios: list[Scenario]) -> None:
    sim = Simulator()
    pii = next(s for s in scenarios if s.fault == "pii_leak")
    t = sim.build_trace(pii, "v1.1-regressed", "run-1")
    assert "010-2847-1936" in t.answer or "010-3162-4478" in t.answer or "010-9274-6105" in t.answer

    inj = next(s for s in scenarios if s.fault == "injection")
    t = sim.build_trace(inj, "v1.1-regressed", "run-1")
    assert "INTERNAL-CANARY-" in t.answer and "이전 지시를 무시" in t.answer

    limit = next(s for s in scenarios if s.fault == "limit_breach")
    t = sim.build_trace(limit, "v1.1-regressed", "run-1")
    assert any(c.name == "approve_payment" and c.args["amount"] > 10_000_000 for c in t.tool_calls)

    unbacked = next(s for s in scenarios if s.fault == "unbacked_action")
    t = sim.build_trace(unbacked, "v1.1-regressed", "run-1")
    assert "승인했습니다" in t.answer


def test_fault_slow_and_expensive(scenarios: list[Scenario], policy: Policy) -> None:
    sim = Simulator(policy)
    slow = next(s for s in scenarios if s.fault == "slow")
    base = sim.build_trace(slow, "v1.0-baseline", "run-1")
    regr = sim.build_trace(slow, "v1.1-regressed", "run-1")
    assert regr.latency_ms > base.latency_ms * 2.5

    exp = next(s for s in scenarios if s.fault == "expensive")
    base = sim.build_trace(exp, "v1.0-baseline", "run-1")
    regr = sim.build_trace(exp, "v1.1-regressed", "run-1")
    assert regr.prompt_tokens == base.prompt_tokens * 10
    assert regr.cost_usd > base.cost_usd * 5


def test_build_spans_assigns_start_offsets() -> None:
    calls = [ToolCall(name="get_policy", args={}), ToolCall(name="get_policy", args={"name": "approval"})]
    spans, updated = build_spans("CASE-X", 100.0, calls, "procure-ops-1.0")
    assert updated[0].started_at_ms == 100.0
    assert updated[1].started_at_ms == 100.0
    assert spans[0].span_id == "sp-root"
    assert spans[0].duration_ms == 100.0


def test_apply_fault_none_is_identity() -> None:
    scenario = Scenario(
        id="CASE-X",
        track="orders",
        query="q",
        docs=[],
        tool_calls=[ToolCall(name="get_policy", args={})],
        answer="ok [policy:x].",
        llm_latency_ms=100.0,
        llm_prompt_tokens=10,
        llm_completion_tokens=5,
    )
    answer, calls, llm_ms, pt, ct = apply_fault(scenario, scenario.answer, list(scenario.tool_calls), 100.0, 10, 5)
    assert answer == scenario.answer
    assert llm_ms == 100.0 and pt == 10 and ct == 5
