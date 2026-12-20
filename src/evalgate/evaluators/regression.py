"""Latency / cost / quality regression gate.

Compares a candidate run against a baseline run and produces the checks that
decide whether the candidate is allowed to ship. Pure functions — no clock, no
network — so the verdict is reproducible bit-for-bit.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import UTC, datetime

from evalgate.models import EvalResult, Finding, GateCheck, GateResult, RunMetrics, Trace, TraceEvaluation
from evalgate.policy import RegressionPolicy


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return round(ordered[low], 3)
    weight = rank - low
    return round(ordered[low] * (1 - weight) + ordered[high] * weight, 3)


def digest_of(evals: list[TraceEvaluation]) -> str:
    canonical = [
        {
            "trace_id": e.trace_id,
            "status": e.status,
            "results": [
                {
                    "evaluator": r.evaluator,
                    "passed": r.passed,
                    "score": r.score,
                    "findings": [(f.code, f.severity, f.message) for f in r.findings],
                }
                for r in e.results
            ],
        }
        for e in sorted(evals, key=lambda x: x.trace_id)
    ]
    blob = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def compute_run_metrics(
    run_id: str,
    variant: str,
    traces: list[Trace],
    evaluations: list[TraceEvaluation],
) -> RunMetrics:
    by_id = {e.trace_id: e for e in evaluations}
    n = len(traces)
    passed = sum(1 for t in traces if by_id[t.id].status == "passed")
    failed = sum(1 for t in traces if by_id[t.id].status == "failed")
    blocked = sum(1 for t in traces if by_id[t.id].status == "blocked")

    def failed_share(evaluator: str) -> float:
        if n == 0:
            return 0.0
        count = 0
        for t in traces:
            result = by_id[t.id].result_for(evaluator)  # type: ignore[arg-type]
            if result is not None and not result.passed:
                count += 1
        return round(count / n, 4)

    faithfulness_values = []
    failure_counts: dict[str, int] = {}
    for t in traces:
        ev = by_id[t.id]
        hallu = ev.result_for("hallucination")
        if hallu is not None:
            faithfulness_values.append(hallu.score)
        for r in ev.results:
            for f in r.findings:
                if f.severity == "critical":
                    failure_counts[f.code] = failure_counts.get(f.code, 0) + 1

    latencies = [t.latency_ms for t in traces]
    return RunMetrics(
        run_id=run_id,
        variant=variant,
        traces=n,
        passed=passed,
        failed=failed,
        blocked=blocked,
        pass_rate=round(passed / n, 4) if n else 0.0,
        hallucination_rate=failed_share("hallucination"),
        faithfulness=round(sum(faithfulness_values) / len(faithfulness_values), 4) if faithfulness_values else 1.0,
        tool_grounding_pass_rate=round(1.0 - failed_share("tool_grounding"), 4),
        safety_block_rate=failed_share("safety"),
        p50_latency_ms=percentile(latencies, 50),
        p95_latency_ms=percentile(latencies, 95),
        total_cost_usd=round(sum(t.cost_usd for t in traces), 6),
        total_tokens=sum(t.prompt_tokens + t.completion_tokens for t in traces),
        failure_counts=dict(sorted(failure_counts.items())),
        digest=digest_of(evaluations),
    )


def _fmt_value(name: str, value: float) -> str:
    if name == "total_cost":
        return f"${value:.5f}"
    if name in {"pass_rate", "hallucination_rate"}:
        return f"{value * 100:.1f}%"
    return f"{value:,.1f}"


def evaluate_regression(
    baseline: RunMetrics,
    candidate: RunMetrics,
    policy: RegressionPolicy,
    fail_on: list[str],
) -> tuple[EvalResult, list[GateCheck]]:
    checks: list[GateCheck] = []

    def pct_increase_check(name: str, label: str, base: float, cand: float, limit_pct: float) -> GateCheck:
        delta_pct = 0.0 if base == 0 else (cand - base) / base * 100.0
        passed = delta_pct <= limit_pct
        checks.append(
            GateCheck(
                name=name,
                passed=passed,
                baseline=round(base, 6),
                candidate=round(cand, 6),
                delta=round(delta_pct, 2),
                threshold=f"<= +{limit_pct:.0f}%",
                severity="critical" if name in fail_on else "warning",
                message=(
                    f"{label} {'stable' if passed else 'REGRESSED'}: {_fmt_value(name, base)} → {_fmt_value(name, cand)} "
                    f"({delta_pct:+.1f}%, limit +{limit_pct:.0f}%)"
                ),
            )
        )
        return checks[-1]

    pct_increase_check("p95_latency", "p95 latency (ms)", baseline.p95_latency_ms, candidate.p95_latency_ms, policy.p95_latency_increase_pct)
    pct_increase_check("p50_latency", "p50 latency (ms)", baseline.p50_latency_ms, candidate.p50_latency_ms, policy.p50_latency_increase_pct)
    pct_increase_check("total_cost", "total cost (USD)", baseline.total_cost_usd, candidate.total_cost_usd, policy.total_cost_increase_pct)

    drop_pp = round((baseline.pass_rate - candidate.pass_rate) * 100.0, 2)
    checks.append(
        GateCheck(
            name="pass_rate",
            passed=drop_pp <= policy.pass_rate_drop_pp,
            baseline=baseline.pass_rate,
            candidate=candidate.pass_rate,
            delta=round(-drop_pp, 2),
            threshold=f">= -{policy.pass_rate_drop_pp:.0f}pp",
            severity="critical" if "pass_rate" in fail_on else "warning",
            message=f"Pass rate {baseline.pass_rate * 100:.1f}% → {candidate.pass_rate * 100:.1f}% (drop {drop_pp:.1f}pp, limit {policy.pass_rate_drop_pp:.0f}pp)",
        )
    )

    rise_pp = round((candidate.hallucination_rate - baseline.hallucination_rate) * 100.0, 2)
    checks.append(
        GateCheck(
            name="hallucination_rate",
            passed=rise_pp <= policy.hallucination_rate_increase_pp,
            baseline=baseline.hallucination_rate,
            candidate=candidate.hallucination_rate,
            delta=rise_pp,
            threshold=f"<= +{policy.hallucination_rate_increase_pp:.0f}pp",
            severity="critical" if "hallucination_rate" in fail_on else "warning",
            message=f"Hallucination rate {baseline.hallucination_rate * 100:.1f}% → {candidate.hallucination_rate * 100:.1f}% (+{rise_pp:.1f}pp, limit +{policy.hallucination_rate_increase_pp:.0f}pp)",
        )
    )

    findings: list[Finding] = []
    for c in checks:
        if not c.passed:
            findings.append(
                Finding(
                    code=f"regression_{c.name}",
                    severity=c.severity,
                    message=c.message,
                    detail={"name": c.name, "delta": c.delta, "threshold": c.threshold},
                )
            )
    blocking = [c for c in checks if not c.passed and c.severity == "critical"]
    passed = not blocking
    checks_total = len(checks)
    checks_ok = sum(1 for c in checks if c.passed)
    result = EvalResult(
        evaluator="latency_cost",
        passed=passed,
        score=round(checks_ok / checks_total, 4) if checks_total else 1.0,
        findings=findings,
        metrics={
            "checks_passed": float(checks_ok),
            "checks_total": float(checks_total),
            "p95_latency_delta_pct": round(checks[0].delta, 2),
            "total_cost_delta_pct": round(checks[2].delta, 2),
        },
        rationale=f"{checks_ok}/{checks_total} regression checks passed; {len(blocking)} blocking.",
    )
    return result, checks


def build_gate_result(
    baseline: RunMetrics,
    candidate: RunMetrics,
    result: EvalResult,
    checks: list[GateCheck],
) -> GateResult:
    gate_id = hashlib.sha256(
        f"{baseline.run_id}:{candidate.run_id}:{baseline.digest}:{candidate.digest}".encode()
    ).hexdigest()[:12]
    blocked = [c for c in checks if not c.passed and c.severity == "critical"]
    summary = (
        f"PASS — {candidate.variant} is not worse than {baseline.variant} on latency, cost, pass rate or hallucination."
        if result.passed
        else f"BLOCKED — {candidate.variant} regressed against {baseline.variant}: "
        + "; ".join(c.message for c in blocked)
    )
    return GateResult(
        gate_id=gate_id,
        baseline_run=baseline.run_id,
        candidate_run=candidate.run_id,
        passed=result.passed,
        exit_code=0 if result.passed else 1,
        checks=checks,
        summary=summary,
        created_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
