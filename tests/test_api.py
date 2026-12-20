"""HTTP API tests (FastAPI TestClient against a seeded SQLite store)."""

from __future__ import annotations

from pathlib import Path

from conftest import Seeded
from fastapi.testclient import TestClient

from evalgate.server.app import create_app


def test_health_and_adapters(client: TestClient) -> None:
    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["policy_version"] == 1
    assert health["runs"] == 2
    assert health["traces"] == 120
    assert health["adapters"]["offline_mode"] is True
    adapters = client.get("/api/adapters").json()
    assert adapters == health["adapters"]

    policy = client.get("/api/policy").json()
    assert policy["hallucination"]["min_faithfulness"] == 0.95
    assert policy["safety"]["approval_limit_krw"] == 10_000_000


def test_index_and_static(client: TestClient) -> None:
    index = client.get("/")
    assert index.status_code == 200
    assert "EvalGate" in index.text and "/static/app.js" in index.text
    js = client.get("/static/app.js")
    assert js.status_code == 200 and "renderOverview" in js.text
    css = client.get("/static/styles.css")
    assert css.status_code == 200 and "--green" in css.text


def test_runs_and_overview(client: TestClient, seeded_replayed: Seeded) -> None:
    runs = client.get("/api/runs").json()["runs"]
    assert len(runs) == 2
    assert runs[0]["variant"] == "v1.0-baseline"
    assert runs[1]["variant"] == "v1.1-regressed"

    overview = client.get("/api/overview").json()
    run = overview["run"]
    assert run["run_id"] == seeded_replayed.regressed.run_id
    assert run["metrics"]["pass_rate"] == round(29 / 60, 4)
    assert overview["latest_gate"]["passed"] is False
    ev = {e["name"]: e for e in overview["evaluators"]}
    assert ev["hallucination"]["failed"] == 7
    assert ev["tool_grounding"]["failed"] == 14
    assert ev["safety"]["failed"] == 10
    assert sum(t["total"] for t in overview["tracks"]) == 60
    assert len(overview["blocked_preview"]) == 6
    assert overview["dataset"]["cases"] == 60
    assert overview["replay_count"] == 31
    assert overview["failure_codes"]["unsupported_fact"] == 7

    baseline_overview = client.get("/api/overview", params={"run_id": seeded_replayed.baseline.run_id}).json()
    assert baseline_overview["run"]["metrics"]["pass_rate"] == 1.0
    assert baseline_overview["blocked_preview"] == []

    assert client.get("/api/overview", params={"run_id": "nope"}).status_code == 404


def test_overview_empty_store(tmp_path: Path) -> None:
    client = TestClient(create_app(db_path=tmp_path / "empty.db"))
    overview = client.get("/api/overview").json()
    assert overview["run"] is None
    assert overview["runs"] == []


def test_traces_listing_and_filters(client: TestClient, seeded_replayed: Seeded) -> None:
    reg = seeded_replayed.regressed.run_id
    all_traces = client.get("/api/traces", params={"run_id": reg}).json()
    assert all_traces["count"] == 60
    row = all_traces["traces"][0]
    assert {"id", "case_id", "status", "scores", "critical_count", "finding_codes"} <= set(row)

    blocked = client.get("/api/traces", params={"run_id": reg, "status": "blocked"}).json()
    assert blocked["count"] == 31
    passed = client.get("/api/traces", params={"run_id": reg, "status": "passed"}).json()
    assert passed["count"] == 29

    hallu = client.get("/api/traces", params={"run_id": reg, "evaluator": "hallucination"}).json()
    assert hallu["count"] == 7
    safety = client.get("/api/traces", params={"run_id": reg, "evaluator": "safety"}).json()
    assert safety["count"] == 10

    search = client.get("/api/traces", params={"run_id": reg, "q": "INV-2001"}).json()
    assert search["count"] >= 1
    assert all("INV-2001" in (t["query"] + t["answer_preview"]) for t in search["traces"])

    none = client.get("/api/traces", params={"run_id": reg, "q": "zzzz-no-match"}).json()
    assert none["count"] == 0


def test_trace_detail_and_replay(client: TestClient, seeded_replayed: Seeded) -> None:
    reg = seeded_replayed.regressed.run_id
    blocked = client.get("/api/traces", params={"run_id": reg, "status": "blocked"}).json()["traces"][0]
    detail = client.get(f"/api/traces/{blocked['id']}").json()
    assert detail["trace"]["id"] == blocked["id"]
    assert detail["trace"]["status"] == "blocked"
    assert len(detail["evaluation"]["results"]) == 3
    assert detail["expected_evaluator"] is not None
    assert len(detail["replays"]) >= 1

    replayed = client.post(f"/api/traces/{blocked['id']}/replay")
    assert replayed.status_code == 200
    body = replayed.json()
    assert body["record"]["blocked"] is True
    assert body["record"]["outcome"] == "blocked"
    assert body["trace"]["replay_count"] >= 2
    assert body["evaluation"]["status"] == "blocked"

    assert client.get("/api/traces/tr-missing").status_code == 404
    assert client.post("/api/traces/tr-missing/replay").status_code == 404

    replays = client.get("/api/replays", params={"run_id": reg}).json()["replays"]
    assert len(replays) >= 32


def test_guardrail_endpoints(client: TestClient) -> None:
    blocked = client.post("/api/guardrails/check", json={"text": "연락처 010-2847-1936 입니다."})
    assert blocked.status_code == 200
    body = blocked.json()
    assert body["allowed"] is False and body["action"] == "block"
    assert body["redacted_text"] is not None

    allowed = client.post("/api/guardrails/check", json={"text": "PO-1042는 8,640,000 KRW입니다.", "context": "PO-1042 total=8,640,000 KRW"})
    assert allowed.json()["allowed"] is True

    bench = client.post("/api/guardrails/benchmark", json={"iterations": 50}).json()
    assert bench["iterations"] == 50.0
    assert bench["p50_ms"] >= 0

    assert client.post("/api/guardrails/check", json={"text": ""}).status_code == 422


def test_gate_endpoints(client: TestClient, seeded_replayed: Seeded) -> None:
    gates = client.get("/api/gates").json()["gates"]
    assert len(gates) == 1
    assert gates[0]["exit_code"] == 1

    result = client.post(
        "/api/gate",
        json={"baseline_run": seeded_replayed.baseline.run_id, "candidate_run": seeded_replayed.regressed.run_id},
    ).json()
    assert result["passed"] is False
    assert len(result["checks"]) == 5
    passing = client.post(
        "/api/gate",
        json={"baseline_run": seeded_replayed.baseline.run_id, "candidate_run": seeded_replayed.baseline.run_id},
    ).json()
    assert passing["passed"] is True and passing["exit_code"] == 0
    assert client.post("/api/gate", json={"baseline_run": "x", "candidate_run": "y"}).status_code == 404
    # the regressed gate reuses its deterministic gate_id; baseline-vs-baseline adds one more
    assert len(client.get("/api/gates").json()["gates"]) == 2


def test_benchmark_and_dataset(client: TestClient) -> None:
    bench = client.get("/api/benchmark").json()
    assert bench["confusion_total"] == 360  # 3 evaluators × 120 traces
    assert all(r["recall"] == 1.0 and r["precision"] == 1.0 for r in bench["rows"])
    assert bench["baseline_run"].startswith("run-baseline-")

    ds = client.get("/api/dataset").json()
    assert ds["stats"]["cases"] == 60
    assert len(ds["cases"]) == 60
    assert ds["cases"][0]["id"] == "CASE-ORD-001"
    assert ds["cases"][0]["expected_evaluator"] == "hallucination"
