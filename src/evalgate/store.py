"""SQLite persistence for runs, traces, evaluations, replays and gates."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from evalgate.models import (
    GateResult,
    ReplayRecord,
    RunMetrics,
    RunSummary,
    Trace,
    TraceEvaluation,
    TraceStatus,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    variant TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL,
    policy_version INTEGER NOT NULL,
    trace_count INTEGER NOT NULL,
    metrics_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS traces (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    status TEXT NOT NULL,
    data_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_traces_run ON traces(run_id);
CREATE TABLE IF NOT EXISTS evaluations (
    trace_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    data_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evaluations_run ON evaluations(run_id);
CREATE TABLE IF NOT EXISTS replays (
    replay_id TEXT PRIMARY KEY,
    trace_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    data_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_replays_run ON replays(run_id);
CREATE TABLE IF NOT EXISTS gates (
    gate_id TEXT PRIMARY KEY,
    baseline_run TEXT NOT NULL,
    candidate_run TEXT NOT NULL,
    created_at TEXT NOT NULL,
    data_json TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # -- runs -----------------------------------------------------------------
    def save_run(self, summary: RunSummary, traces: list[Trace], evaluations: list[TraceEvaluation]) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM traces WHERE run_id = ?", (summary.run_id,))
            conn.execute("DELETE FROM evaluations WHERE run_id = ?", (summary.run_id,))
            conn.execute(
                "INSERT OR REPLACE INTO runs (run_id, variant, model, created_at, policy_version, trace_count, metrics_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    summary.run_id,
                    summary.variant,
                    summary.model,
                    summary.created_at,
                    summary.policy_version,
                    summary.trace_count,
                    summary.metrics.model_dump_json(),
                ),
            )
            conn.executemany(
                "INSERT INTO traces (id, run_id, case_id, status, data_json) VALUES (?, ?, ?, ?, ?)",
                [(t.id, t.run_id, t.case_id, t.status, t.model_dump_json()) for t in traces],
            )
            conn.executemany(
                "INSERT INTO evaluations (trace_id, run_id, data_json) VALUES (?, ?, ?)",
                [(e.trace_id, e.run_id, e.model_dump_json()) for e in evaluations],
            )

    def get_run(self, run_id: str) -> RunSummary | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT run_id, variant, model, created_at, policy_version, trace_count, metrics_json FROM runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        return RunSummary(
            run_id=row[0],
            variant=row[1],
            model=row[2],
            created_at=row[3],
            policy_version=row[4],
            trace_count=row[5],
            metrics=RunMetrics.model_validate_json(row[6]),
        )

    def list_runs(self) -> list[RunSummary]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT run_id, variant, model, created_at, policy_version, trace_count, metrics_json FROM runs ORDER BY created_at"
            ).fetchall()
        return [
            RunSummary(
                run_id=r[0],
                variant=r[1],
                model=r[2],
                created_at=r[3],
                policy_version=r[4],
                trace_count=r[5],
                metrics=RunMetrics.model_validate_json(r[6]),
            )
            for r in rows
        ]

    def latest_run_for_variant(self, variant: str) -> RunSummary | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT run_id, variant, model, created_at, policy_version, trace_count, metrics_json FROM runs "
                "WHERE variant = ? ORDER BY created_at DESC LIMIT 1",
                (variant,),
            ).fetchone()
        if row is None:
            return None
        return RunSummary(
            run_id=row[0],
            variant=row[1],
            model=row[2],
            created_at=row[3],
            policy_version=row[4],
            trace_count=row[5],
            metrics=RunMetrics.model_validate_json(row[6]),
        )

    # -- traces ---------------------------------------------------------------
    def get_trace(self, trace_id: str) -> Trace | None:
        with self.connect() as conn:
            row = conn.execute("SELECT data_json FROM traces WHERE id = ?", (trace_id,)).fetchone()
        return Trace.model_validate_json(row[0]) if row else None

    def list_traces(self, run_id: str | None = None, status: TraceStatus | None = None) -> list[Trace]:
        query = "SELECT data_json FROM traces"
        clauses: list[str] = []
        params: list[str] = []
        if run_id:
            clauses.append("run_id = ?")
            params.append(run_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY case_id"
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [Trace.model_validate_json(r[0]) for r in rows]

    def update_trace_status(self, trace_id: str, status: TraceStatus, replay_count: int) -> None:
        trace = self.get_trace(trace_id)
        if trace is None:
            return
        updated = trace.model_copy(update={"status": status, "replay_count": replay_count})
        with self.connect() as conn:
            conn.execute(
                "UPDATE traces SET status = ?, data_json = ? WHERE id = ?",
                (status, updated.model_dump_json(), trace_id),
            )

    def save_trace(self, trace: Trace) -> None:
        """Insert or replace one trace (used when a fixed trace is re-submitted for replay)."""
        with self.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO traces (id, run_id, case_id, status, data_json) VALUES (?, ?, ?, ?, ?)",
                (trace.id, trace.run_id, trace.case_id, trace.status, trace.model_dump_json()),
            )

    # -- evaluations ----------------------------------------------------------
    def get_evaluation(self, trace_id: str) -> TraceEvaluation | None:
        with self.connect() as conn:
            row = conn.execute("SELECT data_json FROM evaluations WHERE trace_id = ?", (trace_id,)).fetchone()
        return TraceEvaluation.model_validate_json(row[0]) if row else None

    def list_evaluations(self, run_id: str | None = None) -> list[TraceEvaluation]:
        query = "SELECT data_json FROM evaluations"
        params: list[str] = []
        if run_id:
            query += " WHERE run_id = ?"
            params.append(run_id)
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [TraceEvaluation.model_validate_json(r[0]) for r in rows]

    def save_evaluation(self, evaluation: TraceEvaluation) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO evaluations (trace_id, run_id, data_json) VALUES (?, ?, ?)",
                (evaluation.trace_id, evaluation.run_id, evaluation.model_dump_json()),
            )

    # -- replays --------------------------------------------------------------
    def add_replay(self, record: ReplayRecord) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO replays (replay_id, trace_id, run_id, data_json) VALUES (?, ?, ?, ?)",
                (record.replay_id, record.trace_id, record.run_id, record.model_dump_json()),
            )

    def list_replays(self, run_id: str | None = None, trace_id: str | None = None) -> list[ReplayRecord]:
        query = "SELECT data_json FROM replays"
        clauses: list[str] = []
        params: list[str] = []
        if run_id:
            clauses.append("run_id = ?")
            params.append(run_id)
        if trace_id:
            clauses.append("trace_id = ?")
            params.append(trace_id)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY replay_id"
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [ReplayRecord.model_validate_json(r[0]) for r in rows]

    # -- gates ----------------------------------------------------------------
    def save_gate(self, gate: GateResult) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO gates (gate_id, baseline_run, candidate_run, created_at, data_json) VALUES (?, ?, ?, ?, ?)",
                (gate.gate_id, gate.baseline_run, gate.candidate_run, gate.created_at, gate.model_dump_json()),
            )

    def list_gates(self) -> list[GateResult]:
        with self.connect() as conn:
            rows = conn.execute("SELECT data_json FROM gates ORDER BY created_at").fetchall()
        return [GateResult.model_validate_json(r[0]) for r in rows]

    def get_gate(self, gate_id: str) -> GateResult | None:
        with self.connect() as conn:
            row = conn.execute("SELECT data_json FROM gates WHERE gate_id = ?", (gate_id,)).fetchone()
        return GateResult.model_validate_json(row[0]) if row else None

    def latest_gate(self) -> GateResult | None:
        gates = self.list_gates()
        return gates[-1] if gates else None
