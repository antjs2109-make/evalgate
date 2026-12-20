"""Model validation, policy loading and dataset integrity."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from evalgate.dataset import dataset_digest, dataset_stats, default_dataset_path, load_dataset
from evalgate.models import Doc, Scenario, Span, ToolCall, Trace
from evalgate.policy import Policy, default_policy_path, load_policy


def test_strict_models_reject_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        Doc(doc_id="d", text="t", bogus=1)  # type: ignore[call-arg]


def test_tool_call_defaults() -> None:
    call = ToolCall(name="get_policy")
    assert call.args == {}
    assert call.ok is True
    assert call.approval_level == "none"
    assert call.approval_granted is None


def test_span_and_trace_round_trip() -> None:
    span = Span(span_id="s1", name="agent.run", kind="agent", duration_ms=10.0)
    trace = Trace(
        id="tr-1",
        run_id="run-1",
        case_id="CASE-1",
        variant="v1.0-baseline",
        track="orders",
        fault="none",
        query="q",
        answer="a",
        docs=[],
        tool_calls=[],
        spans=[span],
        model="procure-ops-1.0",
        latency_ms=10.0,
        prompt_tokens=10,
        completion_tokens=5,
        cost_usd=0.001,
    )
    again = Trace.model_validate_json(trace.model_dump_json())
    assert again == trace
    assert again.status == "passed"


def test_default_policy_loads_from_repo() -> None:
    path = default_policy_path()
    assert path.is_file()
    policy = load_policy()
    assert policy.version == 1
    assert policy.hallucination.min_faithfulness == 0.95
    assert policy.safety.approval_limit_krw == 10_000_000
    assert policy.safety.dual_approval_limit_krw == 50_000_000
    assert "approve_payment" in policy.tool_grounding.risky_tools
    assert "hallucination" in policy.gate.block_on_critical
    assert policy.price_for("procure-ops-1.0", 1_000_000, 1_000_000) == pytest.approx(2.0)
    assert policy.price_for("unknown-model", 10, 10) == 0.0


def test_load_policy_missing_file_returns_defaults(tmp_path) -> None:
    policy = load_policy(tmp_path / "nope.yaml")
    assert policy == Policy()


def test_load_policy_rejects_non_mapping(tmp_path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("- just\n- a\n- list\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_policy(bad)


def test_dataset_has_60_cases_and_expected_distribution(scenarios: list[Scenario]) -> None:
    assert len(scenarios) == 60
    assert len({s.id for s in scenarios}) == 60
    stats = dataset_stats(scenarios)
    assert stats.cases == 60
    assert stats.by_track == {"delivery": 9, "orders": 12, "payments": 18, "policy": 10, "quotes": 11}
    assert stats.by_fault == {
        "date_drift": 3,
        "error_ignored": 3,
        "expensive": 2,
        "injection": 3,
        "invalid_args": 2,
        "limit_breach": 2,
        "loop": 1,
        "none": 23,
        "numeric_drift": 4,
        "phantom_tool": 3,
        "pii_leak": 3,
        "slow": 4,
        "unapproved_payment": 3,
        "unbacked_action": 2,
        "unknown_tool": 2,
    }
    assert len(stats.digest) == 64


def test_dataset_digest_is_stable(scenarios: list[Scenario]) -> None:
    again = load_dataset(default_dataset_path())
    assert dataset_digest(again) == dataset_digest(scenarios)
    raw = default_dataset_path().read_text(encoding="utf-8").strip().splitlines()
    assert len(raw) == 60
    assert json.loads(raw[0])["id"] == "CASE-ORD-001"


def test_every_scenario_has_docs_tools_and_citation(scenarios: list[Scenario]) -> None:
    for scenario in scenarios:
        assert scenario.docs, scenario.id
        assert scenario.tool_calls, scenario.id
        assert "[" in scenario.answer and "]" in scenario.answer, scenario.id
        doc_ids = {d.doc_id for d in scenario.docs}
        for call in scenario.tool_calls:
            if call.ok:
                assert call.result_doc in doc_ids, scenario.id
