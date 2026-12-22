#!/usr/bin/env python3
"""Run Future AGI's real `ai-evaluation` local metrics over the seeded golden traces.

Future AGI's `ai-evaluation` package ships 72 keyless local metrics
(``from fi.evals import evaluate``), so this script needs **no API key** —
only ``pip install ai-evaluation``. It scores every trace in the seeded SQLite
store (60 baseline + 60 regressed) with Future AGI's ``faithfulness`` and
``hallucination_score`` metrics and writes ``docs/futureagi_evals.json``.

Keyless note: without the optional NLI model (``ai-evaluation[nli]``) or the
hosted Turing engine, Future AGI falls back to a word-overlap heuristic. It
still separates the drifted answers from the baseline on numeric/date drift,
but its absolute scores on Korean prose under-report; EvalGate's deterministic
atom evaluator stays the primary gate (100% recall, 0 FP on the 120 traces).

Usage:
    bash scripts/demo.sh                                  # seed runs/evalgate.db
    PYTHONPATH=src python3 scripts/futureagi_eval.py      # -> docs/futureagi_evals.json
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import json
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from evalgate.store import Store  # noqa: E402

METRICS = ("faithfulness", "hallucination_score")


def _load_evaluate() -> Any:
    try:
        module = importlib.import_module("fi.evals")
    except ImportError as exc:  # pragma: no cover - only when package missing
        raise SystemExit(
            "ai-evaluation is not installed. Run `pip install ai-evaluation` (no API key needed) and retry."
        ) from exc
    return module.evaluate


def _mean(values: list[float]) -> float:
    return round(statistics.mean(values), 4) if values else 0.0


def _variant_summary(cases: list[dict[str, Any]]) -> dict[str, Any]:
    by_fault: dict[str, dict[str, Any]] = {}
    for case in cases:
        bucket = by_fault.setdefault(case["fault"], {"n": 0, "faithfulness": [], "hallucination_score": []})
        bucket["n"] += 1
        bucket["faithfulness"].append(case["faithfulness"])
        bucket["hallucination_score"].append(case["hallucination_score"])
    return {
        "traces": len(cases),
        "faithfulness_mean": _mean([c["faithfulness"] for c in cases]),
        "hallucination_score_mean": _mean([c["hallucination_score"] for c in cases]),
        "by_fault": {
            fault: {
                "n": b["n"],
                "faithfulness_mean": _mean(b["faithfulness"]),
                "hallucination_score_mean": _mean(b["hallucination_score"]),
            }
            for fault, b in sorted(by_fault.items())
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Score EvalGate traces with Future AGI ai-evaluation local metrics")
    parser.add_argument("--db", default=str(ROOT / "runs" / "evalgate.db"))
    parser.add_argument("--out", default=str(ROOT / "docs" / "futureagi_evals.json"))
    args = parser.parse_args()

    evaluate = _load_evaluate()
    store = Store(args.db)
    runs = store.list_runs()
    if not runs:
        raise SystemExit(f"No runs in {args.db}. Run `bash scripts/demo.sh` first.")

    summary: dict[str, Any] = {}
    all_cases: list[dict[str, Any]] = []
    for run in runs:
        cases: list[dict[str, Any]] = []
        for trace in store.list_traces(run_id=run.run_id):
            context = "\n".join(f"[{doc.doc_id}] {doc.text}" for doc in trace.docs)
            scores: dict[str, float] = {}
            for metric in METRICS:
                result = evaluate(metric, output=trace.answer, context=context)
                scores[metric] = round(float(getattr(result, "score", 0.0)), 4)
            cases.append(
                {
                    "variant": run.variant,
                    "run_id": run.run_id,
                    "case_id": trace.case_id,
                    "fault": trace.fault,
                    "status": trace.status,
                    **scores,
                }
            )
        summary[run.variant] = _variant_summary(cases)
        all_cases.extend(cases)

    variants = list(summary)
    deltas: dict[str, float] = {}
    if len(variants) >= 2:
        base, cand = variants[0], variants[1]
        for key in ("faithfulness_mean", "hallucination_score_mean"):
            deltas[key] = round(summary[cand][key] - summary[base][key], 4)

    try:
        version = importlib.metadata.version("ai-evaluation")
    except importlib.metadata.PackageNotFoundError:  # pragma: no cover
        version = "unknown"

    payload = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "package": {"name": "ai-evaluation", "version": version, "mode": "local (no API key, no NLI model)"},
        "metrics": list(METRICS),
        "summary": summary,
        "deltas_regressed_minus_baseline": deltas,
        "cases": all_cases,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"Future AGI ai-evaluation {version} — local metrics, no API key")
    for variant, s in summary.items():
        print(
            f"  {variant}: n={s['traces']}  faithfulness mean={s['faithfulness_mean']:.4f}  "
            f"hallucination_score mean={s['hallucination_score_mean']:.4f}"
        )
        for fault in ("numeric_drift", "date_drift"):
            if fault in s["by_fault"]:
                f = s["by_fault"][fault]
                print(f"      {fault:14s} n={f['n']}  faithfulness={f['faithfulness_mean']:.4f}")
    if deltas:
        print(f"  delta (regressed - baseline): {deltas}")
    print(f"wrote {out_path} ({len(all_cases)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
