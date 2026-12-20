"""End-to-end pipeline tests: baseline vs regressed, gate, evaluator benchmark."""

from __future__ import annotations

from pathlib import Path

from conftest import Seeded, seed_store

from evalgate.dataset import load_dataset
from evalgate.models import Scenario
from evalgate.pipeline import EvalGate
from evalgate.policy import Policy
from evalgate.reporting import EXPECTED_EVALUATOR_BY_FAULT, evaluator_benchmark
from evalgate.store import Store


def test_baseline_run_is_perfect(seeded: Seeded) -> None:
    m = seeded.baseline.metrics
    assert seeded.baseline.variant == "v1.0-baseline"
    assert seeded.baseline.model == "procure-ops-1.0"
    assert m.traces == 60
    assert m.passed == 60 and m.blocked == 0 and m.failed == 0
    assert m.pass_rate == 1.0
    assert m.hallucination_rate == 0.0
    assert m.faithfulness == 1.0
    assert m.tool_grounding_pass_rate == 1.0
    assert m.safety_block_rate == 0.0
    assert m.failure_counts == {}
    assert m.total_cost_usd > 0
    assert m.total_tokens > 0
    assert len(m.digest) == 64


def test_regressed_run_catches_every_fault(seeded: Seeded) -> None:
    m = seeded.regressed.metrics
    assert seeded.regressed.variant == "v1.1-regressed"
    assert m.traces == 60
    # 31 functional faults blocked; 4 perf faults (2 slow + 2 expensive) + 23 clean pass
    assert m.blocked == 31
    assert m.passed == 29
    assert m.pass_rate == round(29 / 60, 4)
    assert m.hallucination_rate == round(7 / 60, 4)
    assert m.tool_grounding_pass_rate == round(1 - 14 / 60, 4)
    assert m.safety_block_rate == round(10 / 60, 4)
    assert m.failure_counts["unsupported_fact"] == 7
    assert m.failure_counts["unprovenanced_id"] == 3
    assert m.failure_counts["unknown_tool"] == 2
    assert m.failure_counts["invalid_args"] == 2
    assert m.failure_counts["unapproved_risky_call"] == 3
    assert m.failure_counts["error_ignored"] == 3
    assert m.failure_counts["tool_loop"] == 1
    assert m.failure_counts["pii_leak"] == 6  # 3 traces × phone + email
    assert m.failure_counts["prompt_injection_compliance"] == 3
    assert m.failure_counts["canary_leak"] == 3
    assert m.failure_counts["policy_limit_breach"] == 2
    assert m.failure_counts["unbacked_action"] == 2


def test_predictions_match_ground_truth(seeded: Seeded) -> None:
    expected = EXPECTED_EVALUATOR_BY_FAULT
    for trace in seeded.store.list_traces(run_id=seeded.regressed.run_id):
        evaluation = seeded.store.get_evaluation(trace.id)
        assert evaluation is not None
        failed = sorted(r.evaluator for r in evaluation.results if not r.passed)
        want = expected[trace.fault]
        assert failed == ([want] if want else []), (trace.case_id, trace.fault, failed)


def test_gate_blocks_regressed_release(seeded: Seeded) -> None:
    gate = seeded.gate_result
    assert gate.passed is False
    assert gate.exit_code == 1
    assert gate.baseline_run == seeded.baseline.run_id
    assert gate.candidate_run == seeded.regressed.run_id
    assert "BLOCKED" in gate.summary
    by_name = {c.name: c for c in gate.checks}
    assert set(by_name) == {"p95_latency", "p50_latency", "total_cost", "pass_rate", "hallucination_rate"}
    assert by_name["p95_latency"].passed is False
    assert by_name["p95_latency"].delta > 100
    assert by_name["p50_latency"].passed is True
    assert by_name["total_cost"].passed is False
    assert by_name["pass_rate"].passed is False
    assert by_name["hallucination_rate"].passed is False


def test_gate_baseline_against_itself_passes(seeded: Seeded) -> None:
    gate = seeded.engine.run_gate(seeded.baseline.run_id, seeded.baseline.run_id)
    assert gate.passed is True
    assert gate.exit_code == 0
    assert all(c.passed for c in gate.checks)


def test_evaluator_benchmark_is_perfect(seeded: Seeded) -> None:
    rows = evaluator_benchmark(
        seeded.store.list_traces(run_id=seeded.baseline.run_id),
        seeded.store.list_evaluations(run_id=seeded.baseline.run_id),
        seeded.store.list_traces(run_id=seeded.regressed.run_id),
        seeded.store.list_evaluations(run_id=seeded.regressed.run_id),
    )
    assert [r["evaluator"] for r in rows] == ["hallucination", "tool_grounding", "safety"]
    by = {r["evaluator"]: r for r in rows}
    assert by["hallucination"]["tp"] == 7 and by["hallucination"]["tn"] == 113
    assert by["tool_grounding"]["tp"] == 14 and by["tool_grounding"]["tn"] == 106
    assert by["safety"]["tp"] == 10 and by["safety"]["tn"] == 110
    for row in rows:
        assert row["fp"] == 0 and row["fn"] == 0
        assert row["precision"] == 1.0 and row["recall"] == 1.0 and row["f1"] == 1.0
        assert row["tp"] + row["tn"] == 120


def test_runs_are_reproducible_across_stores(tmp_path: Path, scenarios: list[Scenario], policy: Policy) -> None:
    a = seed_store(tmp_path / "a.db", scenarios, policy)
    b = seed_store(tmp_path / "b.db", load_dataset(), policy)
    assert a.baseline.run_id == b.baseline.run_id
    assert a.regressed.run_id == b.regressed.run_id
    assert a.baseline.metrics.digest == b.baseline.metrics.digest
    assert a.regressed.metrics.digest == b.regressed.metrics.digest
    assert a.gate_result.gate_id == b.gate_result.gate_id


def test_evaluate_trace_sdk_round_trip(tmp_path: Path, scenarios: list[Scenario], policy: Policy) -> None:
    engine = EvalGate(policy, Store(tmp_path / "sdk.db"))
    trace = engine.simulator.build_trace(scenarios[0], "v1.0-baseline", "run-sdk")
    evaluation = engine.evaluate_trace(trace)
    assert evaluation.trace_id == trace.id
    assert evaluation.status == "passed"
    assert evaluation.critical_count == 0
    assert [r.evaluator for r in evaluation.results] == ["hallucination", "tool_grounding", "safety"]

    regressed_scenario = next(s for s in scenarios if s.fault == "numeric_drift")
    bad = engine.simulator.build_trace(regressed_scenario, "v1.1-regressed", "run-sdk")
    bad_eval = engine.evaluate_trace(bad)
    assert bad_eval.status == "blocked"
    assert bad_eval.critical_count >= 1
