"""FastAPI backend + static SPA for the EvalGate dashboard."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from evalgate import __version__
from evalgate.adapters.offline import adapter_status
from evalgate.dataset import dataset_stats, default_dataset_path, load_dataset
from evalgate.guardrails import benchmark_guard, check_output
from evalgate.models import TraceEvaluation
from evalgate.pipeline import EvalGate
from evalgate.policy import default_policy_path, load_policy
from evalgate.reporting import EXPECTED_EVALUATOR_BY_FAULT, evaluator_benchmark
from evalgate.store import Store

STATIC_DIR = Path(__file__).resolve().parent / "static"
FUNCTIONAL_EVALUATORS = ("hallucination", "tool_grounding", "safety")


class GuardCheckRequest(BaseModel):
    text: str = Field(min_length=1)
    context: str | None = None


class GuardBenchmarkRequest(BaseModel):
    text: str = "PO-1042는 Hanbit Components 주문으로 8,640,000 KRW, 2026-12-27 도착 예정입니다."
    context: str | None = "PO-1042 | total=8,640,000 KRW | eta=2026-12-27"
    iterations: int = Field(default=1000, ge=1, le=5000)


class GateRequest(BaseModel):
    baseline_run: str
    candidate_run: str


def _trace_row(trace: Any, evaluation: TraceEvaluation | None) -> dict[str, Any]:
    scores: dict[str, dict[str, Any]] = {}
    codes: list[str] = []
    critical = 0
    if evaluation is not None:
        critical = evaluation.critical_count
        for result in evaluation.results:
            scores[result.evaluator] = {"score": result.score, "passed": result.passed}
            codes.extend(f.code for f in result.findings if f.severity == "critical")
    return {
        "id": trace.id,
        "case_id": trace.case_id,
        "run_id": trace.run_id,
        "variant": trace.variant,
        "track": trace.track,
        "fault": trace.fault,
        "query": trace.query,
        "answer_preview": trace.answer[:180],
        "status": trace.status,
        "latency_ms": trace.latency_ms,
        "tokens": trace.prompt_tokens + trace.completion_tokens,
        "cost_usd": trace.cost_usd,
        "replay_count": trace.replay_count,
        "critical_count": critical,
        "scores": scores,
        "finding_codes": sorted(set(codes)),
    }


def create_app(
    db_path: str | Path = "runs/evalgate.db",
    policy_path: str | Path | None = None,
    dataset_path: str | Path | None = None,
) -> FastAPI:
    store = Store(db_path)
    policy = load_policy(policy_path if policy_path is not None else default_policy_path())
    engine = EvalGate(policy=policy, store=store)
    resolved_dataset = Path(dataset_path) if dataset_path is not None else default_dataset_path()
    scenarios = load_dataset(resolved_dataset) if resolved_dataset.is_file() else []

    app = FastAPI(title="EvalGate", version=__version__, docs_url="/api/docs", redoc_url=None)
    app.state.store = store
    app.state.engine = engine
    app.state.policy = policy

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "policy_version": policy.version,
            "db": str(store.path),
            "runs": len(store.list_runs()),
            "traces": len(store.list_traces()),
            "adapters": adapter_status(),
        }

    @app.get("/api/runs")
    def list_runs() -> dict[str, Any]:
        return {"runs": [r.model_dump(mode="json") for r in store.list_runs()]}

    @app.get("/api/overview")
    def overview(run_id: str | None = Query(default=None)) -> dict[str, Any]:
        runs = store.list_runs()
        if not runs:
            return {"run": None, "runs": [], "latest_gate": None, "evaluators": [], "tracks": [], "failure_codes": {}, "blocked_preview": [], "dataset": None}
        summary = store.get_run(run_id) if run_id else runs[-1]
        if summary is None:
            raise HTTPException(status_code=404, detail=f"run not found: {run_id}")
        traces = store.list_traces(run_id=summary.run_id)
        evaluations = store.list_evaluations(run_id=summary.run_id)
        by_id = {e.trace_id: e for e in evaluations}

        evaluators: list[dict[str, Any]] = []
        for name in FUNCTIONAL_EVALUATORS:
            failed = 0
            critical = 0
            score_sum = 0.0
            for ev in evaluations:
                result = ev.result_for(name)  # type: ignore[arg-type]
                if result is None:
                    continue
                score_sum += result.score
                if not result.passed:
                    failed += 1
                critical += result.critical_count
            evaluators.append(
                {
                    "name": name,
                    "failed": failed,
                    "passed": len(evaluations) - failed,
                    "critical_findings": critical,
                    "mean_score": round(score_sum / len(evaluations), 4) if evaluations else 0.0,
                    "block_rate": round(failed / len(evaluations), 4) if evaluations else 0.0,
                }
            )

        tracks: dict[str, dict[str, int]] = {}
        for trace in traces:
            bucket = tracks.setdefault(trace.track, {"total": 0, "passed": 0, "blocked": 0})
            bucket["total"] += 1
            bucket["passed" if trace.status == "passed" else "blocked"] += 1
        track_rows = [{"track": k, **v} for k, v in sorted(tracks.items())]

        blocked_preview = [
            {"id": t.id, "case_id": t.case_id, "track": t.track, "query": t.query, "answer_preview": t.answer[:140], "fault": t.fault}
            for t in traces
            if t.status == "blocked"
        ][:6]

        return {
            "run": summary.model_dump(mode="json"),
            "runs": [r.model_dump(mode="json") for r in runs],
            "latest_gate": (g.model_dump(mode="json") if (g := store.latest_gate()) else None),
            "evaluators": evaluators,
            "tracks": track_rows,
            "failure_codes": summary.metrics.failure_counts,
            "blocked_preview": blocked_preview,
            "replay_count": len(store.list_replays(run_id=summary.run_id)),
            "dataset": dataset_stats(scenarios).model_dump(mode="json") if scenarios else None,
            "trace_count": len(traces),
            "evaluated": len(by_id),
        }

    @app.get("/api/traces")
    def list_traces(
        run_id: str | None = Query(default=None),
        status: str | None = Query(default=None),
        evaluator: str | None = Query(default=None),
        q: str | None = Query(default=None),
    ) -> dict[str, Any]:
        traces = store.list_traces(run_id=run_id, status=status)  # type: ignore[arg-type]
        evaluations = store.list_evaluations(run_id=run_id) if (evaluator or run_id) else []
        eval_map: dict[str, TraceEvaluation] = {e.trace_id: e for e in evaluations}
        if not eval_map:
            eval_map = {e.trace_id: e for e in store.list_evaluations()}
        rows = []
        needle = q.lower() if q else None
        for trace in traces:
            evaluation = eval_map.get(trace.id)
            if evaluator and evaluator != "all":
                result = evaluation.result_for(evaluator) if evaluation else None  # type: ignore[arg-type]
                if result is None or result.passed:
                    continue
            if needle and needle not in f"{trace.case_id} {trace.query} {trace.answer} {trace.fault}".lower():
                continue
            rows.append(_trace_row(trace, evaluation))
        return {"traces": rows, "count": len(rows)}

    @app.get("/api/traces/{trace_id}")
    def get_trace(trace_id: str) -> dict[str, Any]:
        trace = store.get_trace(trace_id)
        if trace is None:
            raise HTTPException(status_code=404, detail=f"trace not found: {trace_id}")
        evaluation = store.get_evaluation(trace_id)
        replays = store.list_replays(trace_id=trace_id)
        return {
            "trace": trace.model_dump(mode="json"),
            "evaluation": evaluation.model_dump(mode="json") if evaluation else None,
            "replays": [r.model_dump(mode="json") for r in replays],
            "expected_evaluator": EXPECTED_EVALUATOR_BY_FAULT.get(trace.fault),
        }

    @app.post("/api/traces/{trace_id}/replay")
    def replay_trace(trace_id: str) -> dict[str, Any]:
        try:
            record, trace, evaluation = engine.replay_trace(trace_id, note="dashboard replay")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "record": record.model_dump(mode="json"),
            "trace": trace.model_dump(mode="json"),
            "evaluation": evaluation.model_dump(mode="json"),
        }

    @app.get("/api/replays")
    def list_replays(run_id: str | None = Query(default=None)) -> dict[str, Any]:
        return {"replays": [r.model_dump(mode="json") for r in store.list_replays(run_id=run_id)]}

    @app.post("/api/guardrails/check")
    def guard_check(request: GuardCheckRequest) -> dict[str, Any]:
        decision = check_output(request.text, context=request.context, policy=policy.safety, policy_version=policy.version)
        return decision.model_dump(mode="json")

    @app.post("/api/guardrails/benchmark")
    def guard_benchmark(request: GuardBenchmarkRequest) -> dict[str, Any]:
        return benchmark_guard(request.text, context=request.context, policy=policy.safety, iterations=request.iterations)

    @app.get("/api/gates")
    def list_gates() -> dict[str, Any]:
        return {"gates": [g.model_dump(mode="json") for g in store.list_gates()]}

    @app.post("/api/gate")
    def run_gate(request: GateRequest) -> dict[str, Any]:
        try:
            result = engine.run_gate(request.baseline_run, request.candidate_run)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return result.model_dump(mode="json")

    @app.get("/api/benchmark")
    def benchmark(
        baseline: str | None = Query(default=None),
        candidate: str | None = Query(default=None),
    ) -> dict[str, Any]:
        runs = store.list_runs()
        baseline_run = store.get_run(baseline) if baseline else next((r for r in reversed(runs) if "baseline" in r.variant), None)
        candidate_run = store.get_run(candidate) if candidate else next((r for r in reversed(runs) if "regressed" in r.variant), None)
        if baseline_run is None or candidate_run is None:
            return {"rows": [], "baseline_run": None, "candidate_run": None}
        rows = evaluator_benchmark(
            store.list_traces(run_id=baseline_run.run_id),
            store.list_evaluations(run_id=baseline_run.run_id),
            store.list_traces(run_id=candidate_run.run_id),
            store.list_evaluations(run_id=candidate_run.run_id),
        )
        return {
            "rows": rows,
            "baseline_run": baseline_run.run_id,
            "candidate_run": candidate_run.run_id,
            "confusion_total": sum(int(r["tp"] + r["fp"] + r["fn"] + r["tn"]) for r in rows),
        }

    @app.get("/api/dataset")
    def dataset() -> dict[str, Any]:
        if not scenarios:
            return {"stats": None, "cases": []}
        return {
            "stats": dataset_stats(scenarios).model_dump(mode="json"),
            "cases": [
                {
                    "id": s.id,
                    "track": s.track,
                    "query": s.query,
                    "fault": s.fault,
                    "expected_evaluator": EXPECTED_EVALUATOR_BY_FAULT.get(s.fault),
                }
                for s in scenarios
            ],
        }

    @app.get("/api/adapters")
    def adapters() -> dict[str, Any]:
        return adapter_status()

    @app.get("/api/policy")
    def policy_summary() -> dict[str, Any]:
        return policy.model_dump(mode="json")

    return app
