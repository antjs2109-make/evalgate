"""EvalGate orchestration: evaluate, replay, block, gate."""

from __future__ import annotations

import hashlib
import time
from datetime import UTC, datetime

from evalgate.dataset import dataset_digest
from evalgate.evaluators.grounding import evaluate_tool_grounding
from evalgate.evaluators.hallucination import evaluate_hallucination
from evalgate.evaluators.regression import build_gate_result, compute_run_metrics, evaluate_regression
from evalgate.evaluators.safety import evaluate_safety
from evalgate.models import (
    EvalResult,
    GateResult,
    ReplayRecord,
    RunSummary,
    Scenario,
    Trace,
    TraceEvaluation,
    TraceStatus,
)
from evalgate.policy import Policy, load_policy
from evalgate.simulator import Simulator, variant_slug
from evalgate.store import Store


class EvalGate:
    """The SDK entry point: ``gate = EvalGate(policy, store)``."""

    def __init__(self, policy: Policy | None = None, store: Store | None = None) -> None:
        self.policy = policy or load_policy()
        self.store = store
        self.simulator = Simulator(self.policy)

    # -- evaluation -----------------------------------------------------------
    def evaluate_trace(self, trace: Trace) -> TraceEvaluation:
        p = self.policy
        results: list[EvalResult] = [
            evaluate_hallucination(trace, p.hallucination, p.version),
            evaluate_tool_grounding(trace, p.tool_grounding, p.version),
            evaluate_safety(trace, p.safety, p.version),
        ]
        critical = sum(r.critical_count for r in results)
        blocking = [
            r for r in results if r.critical_count > 0 and r.evaluator in p.gate.block_on_critical
        ]
        status: TraceStatus = "blocked" if blocking else "passed"
        return TraceEvaluation(
            trace_id=trace.id,
            run_id=trace.run_id,
            case_id=trace.case_id,
            status=status,
            results=results,
            critical_count=critical,
            evaluated_policy_version=p.version,
        )

    # -- runs -----------------------------------------------------------------
    def run_variant(
        self,
        scenarios: list[Scenario],
        variant: str = "baseline",
        run_id: str | None = None,
        created_at: str | None = None,
    ) -> RunSummary:
        slug = variant_slug(variant)
        ds_digest = dataset_digest(scenarios)
        if run_id is None:
            suffix = hashlib.sha256(f"{ds_digest}:{variant}".encode()).hexdigest()[:8]
            run_id = f"run-{slug}-{suffix}"
        created = created_at or datetime.now(UTC).isoformat(timespec="seconds")

        traces: list[Trace] = []
        evaluations: list[TraceEvaluation] = []
        for scenario in scenarios:
            trace = self.simulator.build_trace(scenario, variant, run_id)
            evaluation = self.evaluate_trace(trace)
            trace = trace.model_copy(update={"status": evaluation.status})
            traces.append(trace)
            evaluations.append(evaluation)

        metrics = compute_run_metrics(run_id, variant, traces, evaluations)
        summary = RunSummary(
            run_id=run_id,
            variant=variant,
            model=traces[0].model if traces else "",
            created_at=created,
            policy_version=self.policy.version,
            trace_count=len(traces),
            metrics=metrics,
        )
        if self.store is not None:
            self.store.save_run(summary, traces, evaluations)
        return summary

    def run_gate(self, baseline_run_id: str, candidate_run_id: str) -> GateResult:
        if self.store is None:
            raise RuntimeError("run_gate needs a Store to load runs")
        baseline = self.store.get_run(baseline_run_id)
        candidate = self.store.get_run(candidate_run_id)
        if baseline is None or candidate is None:
            raise KeyError(f"run not found: {baseline_run_id if baseline is None else candidate_run_id}")
        regression_result, checks = evaluate_regression(
            baseline.metrics,
            candidate.metrics,
            self.policy.regression,
            self.policy.gate.fail_on,
        )
        gate = build_gate_result(baseline.metrics, candidate.metrics, regression_result, checks)
        self.store.save_gate(gate)
        return gate

    # -- replay & block -------------------------------------------------------
    def replay_trace(self, trace_id: str, note: str = "") -> tuple[ReplayRecord, Trace, TraceEvaluation]:
        if self.store is None:
            raise RuntimeError("replay_trace needs a Store")
        trace = self.store.get_trace(trace_id)
        if trace is None:
            raise KeyError(f"trace not found: {trace_id}")
        started = time.perf_counter()
        evaluation = self.evaluate_trace(trace)
        duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
        replay_count = trace.replay_count + 1
        outcome: TraceStatus = evaluation.status
        blocked = outcome == "blocked"
        replay_id = "rp-" + hashlib.sha256(f"{trace_id}:{replay_count}:{self.policy.version}".encode()).hexdigest()[:12]
        record = ReplayRecord(
            replay_id=replay_id,
            trace_id=trace_id,
            run_id=trace.run_id,
            policy_version=self.policy.version,
            previous_status=trace.status,
            outcome=outcome,
            blocked=blocked,
            critical_count=evaluation.critical_count,
            findings=sum(len(r.findings) for r in evaluation.results),
            duration_ms=duration_ms,
            note=note,
        )
        updated = trace.model_copy(update={"status": outcome, "replay_count": replay_count})
        self.store.save_evaluation(evaluation)
        self.store.update_trace_status(trace_id, outcome, replay_count)
        self.store.add_replay(record)
        return record, updated, evaluation

    def replay_blocked(self, run_id: str, note: str = "") -> list[ReplayRecord]:
        if self.store is None:
            raise RuntimeError("replay_blocked needs a Store")
        records: list[ReplayRecord] = []
        for trace in self.store.list_traces(run_id=run_id, status="blocked"):
            record, _, _ = self.replay_trace(trace.id, note=note)
            records.append(record)
        return records
