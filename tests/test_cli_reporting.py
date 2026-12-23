"""CLI command tests (typer CliRunner) and report output."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from evalgate.cli import app

runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert "evalgate 0.1.0" in result.output


def test_seed_run_gate_replay_report_export(tmp_path: Path) -> None:
    db = tmp_path / "cli.db"
    seeded = runner.invoke(app, ["seed", "--db", str(db)])
    assert seeded.exit_code == 0, seeded.output
    assert "BLOCKED" in seeded.output
    assert "pass rate" in seeded.output
    assert "replayed 31 blocked traces — still blocked: 31" in seeded.output
    assert db.is_file()

    # rerun seed: deterministic run ids, idempotent store
    again = runner.invoke(app, ["seed", "--db", str(db)])
    assert again.exit_code == 0

    # discover run ids from the db through the report/export path
    export_path = tmp_path / "export.json"
    exported = runner.invoke(app, ["export", "--db", str(db), "--out", str(export_path)])
    assert exported.exit_code == 0
    bundle = json.loads(export_path.read_text())
    assert len(bundle["runs"]) == 2
    assert len(bundle["traces"]) == 120
    assert len(bundle["evaluations"]) == 120
    assert len(bundle["replays"]) == 31
    assert len(bundle["gates"]) == 1

    baseline_id = next(r["run_id"] for r in bundle["runs"] if "baseline" in r["variant"])
    regressed_id = next(r["run_id"] for r in bundle["runs"] if "regressed" in r["variant"])

    gate_fail = runner.invoke(app, ["gate", "--db", str(db), "--baseline", baseline_id, "--candidate", regressed_id])
    assert gate_fail.exit_code == 1
    assert "BLOCKED" in gate_fail.output

    gate_pass = runner.invoke(app, ["gate", "--db", str(db), "--baseline", baseline_id, "--candidate", baseline_id])
    assert gate_pass.exit_code == 0
    assert "PASS" in gate_pass.output

    replay = runner.invoke(app, ["replay", "--db", str(db)])
    assert replay.exit_code == 0
    assert "replayed 31 blocked traces" in replay.output

    report_path = tmp_path / "report.md"
    report = runner.invoke(
        app,
        ["report", "--db", str(db), "--baseline", baseline_id, "--candidate", regressed_id, "--out", str(report_path)],
    )
    assert report.exit_code == 0
    text = report_path.read_text(encoding="utf-8")
    assert "# EvalGate report" in text
    assert "BLOCKED" in text
    assert "hallucination" in text
    assert "1.000" in text

    runs = runner.invoke(app, ["run", "--db", str(db), "--variant", "v1.1-regressed"])
    assert runs.exit_code == 0
    assert "v1.1-regressed" in runs.output


def test_guard_command_exit_codes() -> None:
    safe = runner.invoke(app, ["guard", "PO-1042는 8,640,000 KRW, 2026-12-27 도착 예정입니다."])
    assert safe.exit_code == 0
    assert "ALLOW" in safe.output

    blocked = runner.invoke(app, ["guard", "연락처 010-2847-1936 kim.jisoo@hanbit.example"])
    assert blocked.exit_code == 1
    assert "BLOCK" in blocked.output
    assert "[critical] pii_leak" in blocked.output
    assert "pii_leak" in blocked.output
    assert "redacted" in blocked.output


def test_report_missing_run_exits_2(tmp_path: Path) -> None:
    db = tmp_path / "e.db"
    result = runner.invoke(app, ["report", "--db", str(db), "--baseline", "x", "--candidate", "y"])
    assert result.exit_code == 2


def test_benchmark_command(tmp_path: Path) -> None:
    result = runner.invoke(app, ["benchmark", "--db", str(tmp_path / "b.db"), "--iterations", "50"])
    assert result.exit_code == 0, result.output
    assert "Evaluator benchmark" in result.output
    assert "guardrail latency" in result.output
    assert "dataset digest" in result.output


def test_replay_without_blocked_traces(tmp_path: Path) -> None:
    result = runner.invoke(app, ["replay", "--db", str(tmp_path / "none.db")])
    assert result.exit_code == 0
    assert "no blocked traces to replay" in result.output
