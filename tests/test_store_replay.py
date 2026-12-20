"""Store persistence and replay/block behaviour."""

from __future__ import annotations

from pathlib import Path

from conftest import Seeded, seed_store

from evalgate.models import ReplayRecord, Trace
from evalgate.policy import Policy
from evalgate.store import Store


def test_store_persists_runs_traces_and_gates(seeded: Seeded) -> None:
    store = seeded.store
    runs = store.list_runs()
    assert [r.run_id for r in runs] == [seeded.baseline.run_id, seeded.regressed.run_id]
    assert store.get_run("missing") is None
    assert store.get_run(seeded.baseline.run_id).metrics.digest == seeded.baseline.metrics.digest

    traces = store.list_traces(run_id=seeded.regressed.run_id)
    assert len(traces) == 60
    assert len(store.list_traces(run_id=seeded.regressed.run_id, status="blocked")) == 31
    assert len(store.list_traces(run_id=seeded.baseline.run_id, status="passed")) == 60
    assert store.get_trace("missing") is None

    evaluations = store.list_evaluations(run_id=seeded.regressed.run_id)
    assert len(evaluations) == 60
    assert store.get_evaluation("missing") is None

    gates = store.list_gates()
    assert len(gates) == 1 and gates[0].gate_id == seeded.gate_result.gate_id
    assert store.latest_gate().gate_id == seeded.gate_result.gate_id
    assert store.get_gate(gates[0].gate_id) is not None
    assert store.get_gate("nope") is None
    assert store.latest_run_for_variant("v1.0-baseline").run_id == seeded.baseline.run_id


def test_replay_blocked_keeps_failing_traces_blocked(seeded: Seeded) -> None:
    records = seeded.engine.replay_blocked(seeded.regressed.run_id, note="test")
    assert len(records) == 31
    assert all(r.blocked for r in records)
    assert all(r.previous_status == "blocked" and r.outcome == "blocked" for r in records)
    assert all(r.policy_version == 1 for r in records)
    assert all(r.duration_ms >= 0 for r in records)
    assert all(len(r.replay_id) == 15 for r in records)

    # replay_count incremented on each blocked trace, and the record is persisted
    traces = seeded.store.list_traces(run_id=seeded.regressed.run_id, status="blocked")
    assert all(t.replay_count == 1 for t in traces)
    assert len(seeded.store.list_replays(run_id=seeded.regressed.run_id)) == 31
    assert len(seeded.store.list_replays(trace_id=traces[0].id)) == 1

    # replaying again increments deterministically
    record, trace, _ = seeded.engine.replay_trace(traces[0].id, note="second")
    assert trace.replay_count == 2
    assert record.replay_id != records[0].replay_id


def test_replay_releases_a_fixed_trace(seeded: Seeded) -> None:
    blocked = seeded.store.list_traces(run_id=seeded.regressed.run_id, status="blocked")[0]
    # simulate an engineer fixing the answer: re-run the same trace as a clean baseline trace
    fixed_source = next(
        t for t in seeded.store.list_traces(run_id=seeded.baseline.run_id) if t.case_id == blocked.case_id
    )
    fixed = Trace.model_validate(
        {
            **fixed_source.model_dump(mode="json"),
            "id": blocked.id,
            "run_id": blocked.run_id,
            "variant": blocked.variant,
            "fault": blocked.fault,
            "status": "blocked",
        }
    )
    seeded.store.save_trace(fixed)

    record, updated, evaluation = seeded.engine.replay_trace(blocked.id, note="fixed")
    assert record.previous_status == "blocked"
    assert record.outcome == "passed"
    assert record.blocked is False
    assert updated.status == "passed"
    assert evaluation.status == "passed"
    assert seeded.store.get_trace(blocked.id).status == "passed"


def test_replay_missing_trace_raises(seeded: Seeded) -> None:
    try:
        seeded.engine.replay_trace("tr-does-not-exist")
    except KeyError as exc:
        assert "tr-does-not-exist" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected KeyError")


def test_replay_requires_store() -> None:
    from evalgate.pipeline import EvalGate

    engine = EvalGate()
    try:
        engine.replay_trace("x")
    except RuntimeError:
        pass
    else:  # pragma: no cover
        raise AssertionError("expected RuntimeError")


def test_gate_missing_run_raises(seeded: Seeded) -> None:
    try:
        seeded.engine.run_gate("missing", seeded.regressed.run_id)
    except KeyError:
        pass
    else:  # pragma: no cover
        raise AssertionError("expected KeyError")


def test_store_replay_record_round_trip(tmp_path: Path) -> None:
    store = Store(tmp_path / "s.db")
    record = ReplayRecord(
        replay_id="rp-1",
        trace_id="tr-1",
        run_id="run-1",
        policy_version=1,
        previous_status="blocked",
        outcome="blocked",
        blocked=True,
        critical_count=2,
        findings=3,
        duration_ms=0.5,
    )
    store.add_replay(record)
    assert store.list_replays(trace_id="tr-1") == [record]
    assert store.list_replays(run_id="other") == []


def test_seed_replaces_run_idempotently(tmp_path: Path, scenarios, policy: Policy) -> None:
    db = tmp_path / "idem.db"
    first = seed_store(db, scenarios, policy)
    second = seed_store(db, scenarios, policy)
    assert first.baseline.run_id == second.baseline.run_id
    assert len(second.store.list_runs()) == 2
    assert len(second.store.list_traces()) == 120
    assert len(second.store.list_evaluations()) == 120
