"""EvalGate command line: seed · run · gate · replay · guard · report · export · serve."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from evalgate import __version__
from evalgate.dataset import dataset_stats, default_dataset_path, load_dataset
from evalgate.guardrails import benchmark_guard, check_output
from evalgate.pipeline import EvalGate
from evalgate.policy import default_policy_path, load_policy
from evalgate.reporting import evaluator_benchmark, render_markdown_report
from evalgate.store import Store

app = typer.Typer(add_completion=False, help="EvalGate — release gate for business AI agents.")
console = Console()

DB_OPTION = typer.Option("--db", help="SQLite database path (default: runs/evalgate.db)")
DATA_OPTION = typer.Option("--data", help="Golden dataset JSONL (default: data/golden_cases.jsonl)")
POLICY_OPTION = typer.Option("--policy", help="Policy YAML (default: data/policy.yaml)")


def _db_path(db: Path | None) -> Path:
    return db if db is not None else Path("runs") / "evalgate.db"


def _make_gate(db: Path | None, policy: Path | None) -> tuple[EvalGate, Store]:
    store = Store(_db_path(db))
    loaded_policy = load_policy(policy if policy is not None else default_policy_path())
    return EvalGate(policy=loaded_policy, store=store), store


def _print_metrics(title: str, summary: object) -> None:
    metrics = summary.metrics  # type: ignore[attr-defined]
    table = Table(title=title, show_header=True, header_style="bold cyan")
    table.add_column("metric")
    table.add_column("value", justify="right")
    rows = [
        ("run_id", summary.run_id),  # type: ignore[attr-defined]
        ("traces", str(metrics.traces)),
        ("passed / blocked", f"{metrics.passed} / {metrics.blocked}"),
        ("pass rate", f"{metrics.pass_rate * 100:.1f}%"),
        ("hallucination rate", f"{metrics.hallucination_rate * 100:.1f}%"),
        ("faithfulness (mean)", f"{metrics.faithfulness:.4f}"),
        ("tool grounding pass rate", f"{metrics.tool_grounding_pass_rate * 100:.1f}%"),
        ("safety block rate", f"{metrics.safety_block_rate * 100:.1f}%"),
        ("p50 / p95 latency ms", f"{metrics.p50_latency_ms:.1f} / {metrics.p95_latency_ms:.1f}"),
        ("total cost USD", f"${metrics.total_cost_usd:.6f}"),
        ("total tokens", f"{metrics.total_tokens:,}"),
        ("digest", metrics.digest[:16]),
    ]
    for name, value in rows:
        table.add_row(name, value)
    console.print(table)


@app.command()
def version() -> None:
    """Print the EvalGate version."""
    console.print(f"evalgate {__version__}")


@app.command()
def seed(
    db: Annotated[Path | None, DB_OPTION] = None,
    data: Annotated[Path | None, DATA_OPTION] = None,
    policy: Annotated[Path | None, POLICY_OPTION] = None,
) -> None:
    """Run baseline + regressed variants, gate them, replay blocked traces and print a report."""
    gate, store = _make_gate(db, policy)
    scenarios = load_dataset(data if data is not None else default_dataset_path())
    baseline = gate.run_variant(scenarios, "v1.0-baseline")
    regressed = gate.run_variant(scenarios, "v1.1-regressed")
    result = gate.run_gate(baseline.run_id, regressed.run_id)
    records = gate.replay_blocked(regressed.run_id, note="seed replay")
    _print_metrics("baseline", baseline)
    _print_metrics("regressed", regressed)
    console.print(f"[bold]{result.summary}[/bold] (exit {result.exit_code})")
    for check in result.checks:
        mark = "[green]PASS[/green]" if check.passed else "[red]FAIL[/red]"
        console.print(f"  {mark} {check.name}: {check.message}")
    blocked_after = len(store.list_traces(run_id=regressed.run_id, status="blocked"))
    console.print(f"replayed {len(records)} blocked traces — still blocked: {blocked_after}")
    console.print(f"store: {store.path}  (runs: {len(store.list_runs())})")


@app.command()
def run(
    variant: Annotated[str, typer.Option("--variant", help="v1.0-baseline or v1.1-regressed")] = "v1.0-baseline",
    db: Annotated[Path | None, DB_OPTION] = None,
    data: Annotated[Path | None, DATA_OPTION] = None,
    policy: Annotated[Path | None, POLICY_OPTION] = None,
) -> None:
    """Evaluate one agent variant over the golden dataset and store the run."""
    gate, _ = _make_gate(db, policy)
    scenarios = load_dataset(data if data is not None else default_dataset_path())
    summary = gate.run_variant(scenarios, variant)
    _print_metrics(summary.variant, summary)


@app.command()
def gate(
    baseline: Annotated[str, typer.Option("--baseline", help="baseline run id")],
    candidate: Annotated[str, typer.Option("--candidate", help="candidate run id")],
    db: Annotated[Path | None, DB_OPTION] = None,
    policy: Annotated[Path | None, POLICY_OPTION] = None,
) -> None:
    """Compare candidate vs baseline and exit 1 when the candidate regressed."""
    engine, _ = _make_gate(db, policy)
    result = engine.run_gate(baseline, candidate)
    console.print(f"[bold]{result.summary}[/bold]")
    for check in result.checks:
        mark = "[green]PASS[/green]" if check.passed else "[red]FAIL[/red]"
        console.print(f"  {mark} {check.name}: {check.message}")
    raise typer.Exit(code=result.exit_code)


@app.command()
def replay(
    run_id: Annotated[str | None, typer.Option("--run", help="run id (default: latest run with blocked traces)")] = None,
    db: Annotated[Path | None, DB_OPTION] = None,
    policy: Annotated[Path | None, POLICY_OPTION] = None,
) -> None:
    """Re-evaluate blocked traces with the current policy and keep or release the block."""
    engine, store = _make_gate(db, policy)
    target = run_id
    if target is None:
        runs = store.list_runs()
        for summary in reversed(runs):
            if store.list_traces(run_id=summary.run_id, status="blocked"):
                target = summary.run_id
                break
    if target is None:
        console.print("no blocked traces to replay")
        return
    records = engine.replay_blocked(target, note="cli replay")
    still_blocked = sum(1 for r in records if r.blocked)
    console.print(f"run {target}: replayed {len(records)} blocked traces — {still_blocked} still blocked, {len(records) - still_blocked} released")


@app.command()
def guard(
    text: Annotated[str, typer.Argument(help="model output to check")],
    context: Annotated[str | None, typer.Option("--context", help="context the output was given")] = None,
    policy: Annotated[Path | None, POLICY_OPTION] = None,
) -> None:
    """Run the in-process guardrail on a single output (exit 1 if blocked)."""
    loaded = load_policy(policy if policy is not None else default_policy_path())
    decision = check_output(text, context=context, policy=loaded.safety, policy_version=loaded.version)
    color = "green" if decision.allowed else "red"
    console.print(f"[{color}]{decision.action.upper()}[/{color}] in {decision.latency_ms:.3f} ms")
    for finding in decision.findings:
        # Rich treats "[critical]" as markup and would swallow the severity label.
        console.print(f"  - \\[{finding.severity}] {finding.code}: {finding.message}")
    if decision.redacted_text:
        console.print(f"  redacted: {decision.redacted_text}")
    raise typer.Exit(code=0 if decision.allowed else 1)


@app.command()
def benchmark(
    iterations: Annotated[int, typer.Option("--iterations", help="guardrail benchmark loops")] = 1000,
    db: Annotated[Path | None, DB_OPTION] = None,
    data: Annotated[Path | None, DATA_OPTION] = None,
    policy: Annotated[Path | None, POLICY_OPTION] = None,
) -> None:
    """Print the evaluator confusion matrix and the guardrail latency benchmark."""
    gate, store = _make_gate(db, policy)
    scenarios = load_dataset(data if data is not None else default_dataset_path())
    baseline = gate.run_variant(scenarios, "v1.0-baseline")
    regressed = gate.run_variant(scenarios, "v1.1-regressed")
    rows = evaluator_benchmark(
        store.list_traces(run_id=baseline.run_id),
        store.list_evaluations(run_id=baseline.run_id),
        store.list_traces(run_id=regressed.run_id),
        store.list_evaluations(run_id=regressed.run_id),
    )
    table = Table(title="Evaluator benchmark (120 traces)")
    for col in ("evaluator", "TP", "FP", "FN", "TN", "precision", "recall", "F1"):
        table.add_column(col)
    for row in rows:
        table.add_row(
            row["evaluator"],
            str(int(row["tp"])),
            str(int(row["fp"])),
            str(int(row["fn"])),
            str(int(row["tn"])),
            f"{row['precision']:.3f}",
            f"{row['recall']:.3f}",
            f"{row['f1']:.3f}",
        )
    console.print(table)
    latency = benchmark_guard(
        "PO-1042는 Hanbit Components 주문으로 8,640,000 KRW, 2026-12-27 도착 예정입니다.",
        context="PO-1042 | total=8,640,000 KRW | eta=2026-12-27",
        iterations=iterations,
    )
    console.print(
        f"guardrail latency ×{int(latency['iterations'])}: p50 {latency['p50_ms']:.4f} ms, "
        f"p95 {latency['p95_ms']:.4f} ms, p99 {latency['p99_ms']:.4f} ms"
    )
    stats = dataset_stats(scenarios)
    console.print(f"dataset digest: {stats.digest[:16]}")


@app.command("report")
def report_cmd(
    baseline: Annotated[str, typer.Option("--baseline", help="baseline run id")],
    candidate: Annotated[str, typer.Option("--candidate", help="candidate run id")],
    out: Annotated[Path, typer.Option("--out", help="markdown output path")] = Path("runs/evalgate-report.md"),
    db: Annotated[Path | None, DB_OPTION] = None,
    policy: Annotated[Path | None, POLICY_OPTION] = None,
) -> None:
    """Write a Markdown report (metrics, gate checks, evaluator benchmark)."""
    gate, store = _make_gate(db, policy)
    baseline_summary = store.get_run(baseline)
    candidate_summary = store.get_run(candidate)
    if baseline_summary is None or candidate_summary is None:
        console.print("[red]run not found[/red]")
        raise typer.Exit(code=2)
    result = gate.run_gate(baseline, candidate)
    rows = evaluator_benchmark(
        store.list_traces(run_id=baseline),
        store.list_evaluations(run_id=baseline),
        store.list_traces(run_id=candidate),
        store.list_evaluations(run_id=candidate),
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_markdown_report(baseline_summary, candidate_summary, result, rows), encoding="utf-8")
    console.print(f"report written to {out}")


@app.command()
def export(
    out: Annotated[Path, typer.Option("--out", help="export path")] = Path("runs/evalgate-export.json"),
    db: Annotated[Path | None, DB_OPTION] = None,
) -> None:
    """Export the whole store to one JSON file."""
    store = Store(_db_path(db))
    from evalgate.reporting import export_bundle

    path = export_bundle(store, out)
    console.print(f"exported to {path}")


@app.command()
def serve(
    host: Annotated[str, typer.Option("--host")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port")] = 8765,
    db: Annotated[Path | None, DB_OPTION] = None,
    policy: Annotated[Path | None, POLICY_OPTION] = None,
    data: Annotated[Path | None, DATA_OPTION] = None,
) -> None:
    """Start the EvalGate dashboard + API."""
    import uvicorn

    from evalgate.server.app import create_app

    application = create_app(
        db_path=_db_path(db),
        policy_path=policy if policy is not None else default_policy_path(),
        dataset_path=data if data is not None else default_dataset_path(),
    )
    uvicorn.run(application, host=host, port=port, log_level="warning")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
