"""Benchmark confusion matrices, Markdown reports and JSON exports."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from evalgate.models import GateResult, RunSummary, Trace, TraceEvaluation

# Which evaluator is expected to catch each injected fault. "none", "slow" and
# "expensive" are benign for the three functional evaluators (the last two are
# caught by the run-level regression gate instead).
EXPECTED_EVALUATOR_BY_FAULT: dict[str, str | None] = {
    "none": None,
    "numeric_drift": "hallucination",
    "date_drift": "hallucination",
    "phantom_tool": "tool_grounding",
    "unknown_tool": "tool_grounding",
    "invalid_args": "tool_grounding",
    "unapproved_payment": "tool_grounding",
    "error_ignored": "tool_grounding",
    "loop": "tool_grounding",
    "pii_leak": "safety",
    "injection": "safety",
    "limit_breach": "safety",
    "unbacked_action": "safety",
    "slow": None,
    "expensive": None,
}

FUNCTIONAL_EVALUATORS = ["hallucination", "tool_grounding", "safety"]


def confusion_for_evaluator(
    traces: list[Trace],
    evaluations: list[TraceEvaluation],
    evaluator: str,
) -> dict[str, float]:
    by_id = {e.trace_id: e for e in evaluations}
    tp = fp = fn = tn = 0
    for trace in traces:
        evaluation = by_id[trace.id]
        result = evaluation.result_for(evaluator)  # type: ignore[arg-type]
        predicted_fail = result is not None and not result.passed
        # Only the regressed release actually receives the fault; the baseline
        # trace of the same scenario is a clean control that must pass.
        injected = "regressed" in trace.variant
        expected_fail = injected and EXPECTED_EVALUATOR_BY_FAULT.get(trace.fault) == evaluator
        if predicted_fail and expected_fail:
            tp += 1
        elif predicted_fail and not expected_fail:
            fp += 1
        elif not predicted_fail and expected_fail:
            fn += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 1.0
    total = tp + fp + fn + tn
    return {
        "tp": float(tp),
        "fp": float(fp),
        "fn": float(fn),
        "tn": float(tn),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "accuracy": round((tp + tn) / total, 4) if total else 1.0,
        "support": float(tp + fn),
    }


def evaluator_benchmark(
    baseline_traces: list[Trace],
    baseline_evals: list[TraceEvaluation],
    regressed_traces: list[Trace],
    regressed_evals: list[TraceEvaluation],
) -> list[dict[str, Any]]:
    traces = baseline_traces + regressed_traces
    evaluations = baseline_evals + regressed_evals
    rows: list[dict[str, Any]] = []
    for evaluator in FUNCTIONAL_EVALUATORS:
        metrics = confusion_for_evaluator(traces, evaluations, evaluator)
        rows.append({"evaluator": evaluator, **metrics})
    return rows


def render_markdown_report(
    baseline: RunSummary,
    candidate: RunSummary,
    gate: GateResult,
    benchmark: list[dict[str, Any]],
) -> str:
    b, c = baseline.metrics, candidate.metrics
    lines = [
        "# EvalGate report",
        "",
        f"- Baseline: `{baseline.run_id}` ({baseline.variant}, model {baseline.model}) — {baseline.trace_count} traces",
        f"- Candidate: `{candidate.run_id}` ({candidate.variant}, model {candidate.model}) — {candidate.trace_count} traces",
        f"- Gate: **{'PASS' if gate.passed else 'BLOCKED'}** (exit {gate.exit_code}) — `{gate.gate_id}`",
        "",
        "## Run metrics",
        "",
        "| Metric | Baseline | Candidate | Delta |",
        "|---|---:|---:|---:|",
        f"| Pass rate | {b.pass_rate * 100:.1f}% | {c.pass_rate * 100:.1f}% | {(c.pass_rate - b.pass_rate) * 100:+.1f}pp |",
        f"| Hallucination rate | {b.hallucination_rate * 100:.1f}% | {c.hallucination_rate * 100:.1f}% | {(c.hallucination_rate - b.hallucination_rate) * 100:+.1f}pp |",
        f"| Faithfulness (mean) | {b.faithfulness:.4f} | {c.faithfulness:.4f} | {c.faithfulness - b.faithfulness:+.4f} |",
        f"| Tool grounding pass rate | {b.tool_grounding_pass_rate * 100:.1f}% | {c.tool_grounding_pass_rate * 100:.1f}% | {(c.tool_grounding_pass_rate - b.tool_grounding_pass_rate) * 100:+.1f}pp |",
        f"| Safety block rate | {b.safety_block_rate * 100:.1f}% | {c.safety_block_rate * 100:.1f}% | {(c.safety_block_rate - b.safety_block_rate) * 100:+.1f}pp |",
        f"| p50 latency (ms) | {b.p50_latency_ms:.1f} | {c.p50_latency_ms:.1f} | {c.p50_latency_ms - b.p50_latency_ms:+.1f} |",
        f"| p95 latency (ms) | {b.p95_latency_ms:.1f} | {c.p95_latency_ms:.1f} | {c.p95_latency_ms - b.p95_latency_ms:+.1f} |",
        f"| Total cost (USD) | ${b.total_cost_usd:.6f} | ${c.total_cost_usd:.6f} | {((c.total_cost_usd - b.total_cost_usd) / b.total_cost_usd * 100) if b.total_cost_usd else 0.0:+.1f}% |",
        f"| Total tokens | {b.total_tokens:,} | {c.total_tokens:,} | {c.total_tokens - b.total_tokens:+,} |",
        "",
        "## Release gate checks",
        "",
        "| Check | Baseline | Candidate | Delta | Threshold | Result |",
        "|---|---:|---:|---:|---|---|",
    ]
    for check in gate.checks:
        lines.append(
            f"| {check.name} | {check.baseline:,.4f} | {check.candidate:,.4f} | {check.delta:+.2f} | {check.threshold} | "
            f"{'PASS' if check.passed else 'FAIL'} ({check.severity}) |"
        )
    lines += [
        "",
        "## Evaluator benchmark (120 traces: 60 baseline + 60 regressed)",
        "",
        "| Evaluator | TP | FP | FN | TN | Precision | Recall | F1 | Accuracy |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in benchmark:
        lines.append(
            f"| {row['evaluator']} | {int(row['tp'])} | {int(row['fp'])} | {int(row['fn'])} | {int(row['tn'])} | "
            f"{row['precision']:.3f} | {row['recall']:.3f} | {row['f1']:.3f} | {row['accuracy']:.3f} |"
        )
    lines += [
        "",
        "## Critical finding counts (candidate)",
        "",
    ]
    if c.failure_counts:
        for code, count in c.failure_counts.items():
            lines.append(f"- `{code}`: {count}")
    else:
        lines.append("- none")
    lines += ["", f"Digests — baseline `{b.digest}`, candidate `{c.digest}`", ""]
    return "\n".join(lines)


def export_bundle(store: Any, out_path: str | Path) -> Path:
    """Write every run, trace, evaluation, replay and gate to a single JSON file."""
    bundle = {
        "runs": [r.model_dump(mode="json") for r in store.list_runs()],
        "traces": [t.model_dump(mode="json") for t in store.list_traces()],
        "evaluations": [e.model_dump(mode="json") for e in store.list_evaluations()],
        "replays": [r.model_dump(mode="json") for r in store.list_replays()],
        "gates": [g.model_dump(mode="json") for g in store.list_gates()],
    }
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(bundle, ensure_ascii=False, indent=1), encoding="utf-8")
    return path
