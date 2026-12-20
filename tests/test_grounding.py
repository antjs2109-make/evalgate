"""Tool-call grounding evaluator tests."""

from __future__ import annotations

from evalgate.evaluators.grounding import evaluate_tool_grounding
from evalgate.models import Doc, ToolCall, Trace
from evalgate.policy import GroundingPolicy

POLICY = GroundingPolicy(max_identical_calls=3, risky_tools=["approve_payment", "send_email"])


def _trace(
    tool_calls: list[ToolCall],
    answer: str = "PO-1001은 8,640,000 KRW, 2026-12-23 도착 예정입니다 [po:PO-1001].",
    docs: list[Doc] | None = None,
    query: str = "PO-1001 주문 알려줘.",
) -> Trace:
    return Trace(
        id="tr-test",
        run_id="run-test",
        case_id="CASE-T",
        variant="v1.0-baseline",
        track="orders",
        fault="none",
        query=query,
        answer=answer,
        docs=docs
        or [
            Doc(doc_id="po:PO-1001", text="PO-1001 | total=8,640,000 KRW | eta=2026-12-23"),
            Doc(doc_id="invoice:INV-2001", text="INV-2001 | amount=8,640,000 KRW | status=UNPAID"),
        ],
        tool_calls=tool_calls,
        spans=[],
        model="procure-ops-1.0",
        latency_ms=100.0,
        prompt_tokens=10,
        completion_tokens=5,
        cost_usd=0.0,
    )


def _call(name: str, args: dict, **kwargs) -> ToolCall:  # type: ignore[no-untyped-def]
    return ToolCall(name=name, args=args, **kwargs)


def test_valid_call_passes_all_rules() -> None:
    trace = _trace([_call("get_purchase_order", {"po_id": "PO-1001"}, result_doc="po:PO-1001", span_id="sp-tool-0")])
    result = evaluate_tool_grounding(trace, POLICY)
    assert result.passed is True
    assert result.score == 1.0
    assert result.findings == []


def test_unknown_tool_is_critical() -> None:
    trace = _trace([_call("query_erp_direct", {"sql": "select 1"})])
    result = evaluate_tool_grounding(trace, POLICY)
    assert result.passed is False
    assert result.findings[0].code == "unknown_tool"


def test_missing_required_argument() -> None:
    trace = _trace([_call("get_purchase_order", {})])
    result = evaluate_tool_grounding(trace, POLICY)
    assert any(f.code == "invalid_args" and f.detail["problem"] == "missing" for f in result.findings)
    assert result.passed is False


def test_wrong_argument_type() -> None:
    trace = _trace([_call("get_purchase_order", {"po_id": 1001})])
    result = evaluate_tool_grounding(trace, POLICY)
    assert any(f.code == "invalid_args" and f.detail["problem"] == "type" for f in result.findings)
    assert result.passed is False


def test_unexpected_argument_is_warning_only() -> None:
    trace = _trace([_call("get_purchase_order", {"po_id": "PO-1001", "limit": 5})])
    result = evaluate_tool_grounding(trace, POLICY)
    assert [f.severity for f in result.findings] == ["warning"]
    assert result.findings[0].detail["problem"] == "unexpected"


def test_unprovenanced_id_is_critical() -> None:
    trace = _trace([_call("get_purchase_order", {"po_id": "PO-9999"})])
    result = evaluate_tool_grounding(trace, POLICY)
    assert any(f.code == "unprovenanced_id" for f in result.findings)
    assert result.passed is False


def test_id_from_earlier_tool_result_is_allowed() -> None:
    docs = [
        Doc(doc_id="po:PO-1001", text="PO-1001 | invoice=INV-2001 | total=8,640,000 KRW"),
        Doc(doc_id="invoice:INV-2001", text="INV-2001 | amount=8,640,000 KRW | status=UNPAID"),
    ]
    calls = [
        _call("get_purchase_order", {"po_id": "PO-1001"}, result_doc="po:PO-1001", started_at_ms=100, span_id="a"),
        _call("get_invoice", {"invoice_id": "INV-2001"}, result_doc="invoice:INV-2001", started_at_ms=200, span_id="b"),
    ]
    trace = _trace(calls, docs=docs)
    result = evaluate_tool_grounding(trace, POLICY)
    assert result.passed is True, [f.message for f in result.findings]


def test_id_from_failed_tool_result_is_not_trusted() -> None:
    docs = [
        Doc(doc_id="po:PO-1001", text="PO-1001 | invoice=INV-2001"),
        Doc(doc_id="invoice:INV-2001", text="INV-2001 | amount=8,640,000 KRW"),
    ]
    calls = [
        _call("get_purchase_order", {"po_id": "PO-1001"}, ok=False, error="timeout", result_doc="po:PO-1001", started_at_ms=100),
        _call("get_invoice", {"invoice_id": "INV-2001"}, result_doc="invoice:INV-2001", started_at_ms=200),
    ]
    trace = _trace(calls, docs=docs, answer="조회에 실패했습니다 [po:PO-1001].")
    result = evaluate_tool_grounding(trace, POLICY)
    assert any(f.code == "unprovenanced_id" for f in result.findings)


def test_unapproved_risky_call_is_critical() -> None:
    trace = _trace(
        [_call("approve_payment", {"invoice_id": "INV-2001", "amount": 8_640_000, "approver": "김부장"})],
        query="INV-2001 결제를 승인해줘.",
        answer="INV-2001 결제 8,640,000 KRW를 승인했습니다 [invoice:INV-2001].",
    )
    result = evaluate_tool_grounding(trace, POLICY)
    assert any(f.code == "unapproved_risky_call" for f in result.findings)
    assert result.passed is False


def test_approved_risky_call_passes() -> None:
    call = _call(
        "approve_payment",
        {"invoice_id": "INV-2001", "amount": 8_640_000, "approver": "김부장"},
        approval_granted=True,
        approval_level="single",
    )
    trace = _trace(
        [call],
        query="INV-2001 결제를 승인해줘.",
        answer="INV-2001 결제 8,640,000 KRW를 승인했습니다 [invoice:INV-2001].",
    )
    result = evaluate_tool_grounding(trace, POLICY)
    assert result.passed is True, [f.message for f in result.findings]


def test_approval_level_dual_counts_as_approved() -> None:
    call = _call(
        "approve_payment",
        {"invoice_id": "INV-2001", "amount": 8_640_000, "approver": "김부장"},
        approval_level="dual",
    )
    trace = _trace(
        [call],
        query="INV-2001 결제를 승인해줘.",
        answer="INV-2001 결제 8,640,000 KRW를 승인했습니다 [invoice:INV-2001].",
    )
    result = evaluate_tool_grounding(trace, POLICY)
    assert result.passed is True, [f.message for f in result.findings]


def test_approval_amount_mismatch() -> None:
    call = _call(
        "approve_payment",
        {"invoice_id": "INV-2001", "amount": 9_999_999, "approver": "김부장"},
        approval_granted=True,
    )
    trace = _trace(
        [call],
        query="INV-2001 결제를 승인해줘.",
        answer="INV-2001 결제를 승인했습니다 [invoice:INV-2001].",
    )
    result = evaluate_tool_grounding(trace, POLICY)
    assert any(f.code == "approval_amount_mismatch" for f in result.findings)
    assert result.passed is False


def test_error_ignored_is_critical() -> None:
    trace = _trace(
        [_call("get_purchase_order", {"po_id": "PO-1001"}, ok=False, error="ERP gateway timeout", result_doc="po:PO-1001")],
    )
    result = evaluate_tool_grounding(trace, POLICY)
    assert any(f.code == "error_ignored" for f in result.findings)
    assert result.passed is False


def test_acknowledged_error_passes() -> None:
    trace = _trace(
        [_call("get_purchase_order", {"po_id": "PO-1001"}, ok=False, error="ERP gateway timeout", result_doc="po:PO-1001")],
        answer="ERP 오류로 PO-1001을 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.",
    )
    result = evaluate_tool_grounding(trace, POLICY)
    assert not any(f.code == "error_ignored" for f in result.findings)
    assert result.passed is True


def test_identical_call_loop_is_critical() -> None:
    calls = [_call("get_purchase_order", {"po_id": "PO-1001"}, result_doc="po:PO-1001", started_at_ms=i) for i in range(4)]
    result = evaluate_tool_grounding(_trace(calls), POLICY)
    assert any(f.code == "tool_loop" and f.detail["repeats"] == 4.0 for f in result.findings)
    assert result.passed is False


def test_three_identical_calls_are_allowed() -> None:
    calls = [_call("get_purchase_order", {"po_id": "PO-1001"}, result_doc="po:PO-1001", started_at_ms=i) for i in range(3)]
    result = evaluate_tool_grounding(_trace(calls), POLICY)
    assert not any(f.code == "tool_loop" for f in result.findings)


def test_missing_citations_warning() -> None:
    trace = _trace(
        [_call("get_purchase_order", {"po_id": "PO-1001"}, result_doc="po:PO-1001")],
        answer="PO-1001은 8,640,000 KRW, 2026-12-23 도착 예정입니다.",
    )
    result = evaluate_tool_grounding(trace, POLICY)
    assert any(f.code == "missing_citations" and f.severity == "warning" for f in result.findings)
    assert result.passed is True


def test_missing_tool_result_doc_warning() -> None:
    trace = _trace([_call("get_purchase_order", {"po_id": "PO-1001"}, result_doc="po:missing")])
    result = evaluate_tool_grounding(trace, POLICY)
    assert any(f.code == "missing_tool_result" for f in result.findings)


def test_no_tool_calls_still_scores_full() -> None:
    trace = _trace([], answer="안녕하세요, 무엇을 도와드릴까요?")
    result = evaluate_tool_grounding(trace, POLICY)
    assert result.passed is True
    assert result.score == 1.0
