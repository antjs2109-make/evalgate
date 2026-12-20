"""Hallucination / faithfulness evaluator tests."""

from __future__ import annotations

from evalgate.evaluators.hallucination import (
    canonical_date,
    canonical_number,
    evaluate_hallucination,
    extract_atoms,
    index_doc,
    split_sentences,
)
from evalgate.models import Doc, Trace
from evalgate.policy import HallucinationPolicy


def _trace(answer: str, docs: list[Doc] | None = None, query: str = "q") -> Trace:
    return Trace(
        id="tr-test",
        run_id="run-test",
        case_id="CASE-T",
        variant="v1.0-baseline",
        track="orders",
        fault="none",
        query=query,
        answer=answer,
        docs=docs or [Doc(doc_id="po:PO-1001", text="PO-1001 | total=8,640,000 KRW | eta=2026-12-23 | status=IN_TRANSIT")],
        tool_calls=[],
        spans=[],
        model="procure-ops-1.0",
        latency_ms=100.0,
        prompt_tokens=10,
        completion_tokens=5,
        cost_usd=0.0,
    )


def test_atom_extraction_kinds() -> None:
    atoms = extract_atoms("PO-1001은 8,640,000 KRW, 2026-12-23 도착, 할인 7.5%, 수량 120,000 ea, 단가 ₩38 [po:PO-1001].")
    kinds = [a.kind for a in atoms]
    assert kinds.count("id") == 1  # citation stripped
    assert kinds.count("money") == 2
    assert kinds.count("date") == 1
    assert kinds.count("pct") == 1
    assert any(a.kind == "qty" for a in atoms)
    values = {a.value for a in atoms}
    assert "8640000" in values
    assert "2026-12-23" in values


def test_korean_particles_do_not_hide_ids_or_dates() -> None:
    atoms = extract_atoms("PO-1042는 2026-12-27입니다.")
    assert {a.kind for a in atoms} == {"id", "date"}
    assert atoms[0].value == "PO-1042"


def test_korean_date_formats_and_amounts() -> None:
    atoms = extract_atoms("2026년 12월 1일부터 KRW 5000000 이며 12월 25일 마감입니다.")
    assert any(a.kind == "date" and a.value == "2026-12-01" for a in atoms)
    assert any(a.kind == "money" and a.value == "5000000" for a in atoms)
    assert any(a.kind == "date" and a.value == "12-25" for a in atoms)
    assert canonical_date("2026", "1", "5") == "2026-01-05"
    assert canonical_number("1,234,000") == "1234000"
    assert canonical_number("38.50") == "38.5"


def test_split_sentences() -> None:
    sentences = split_sentences("첫 문장입니다. 두 번째입니다!\n세 번째?")
    assert len(sentences) == 3


def test_doc_index_supports_short_dates() -> None:
    idx = index_doc(Doc(doc_id="d", text="due_date=2027-01-15 | amount=8,640,000 KRW | PO-1042"))
    assert "2027-01-15" in idx.dates
    assert "01-15" in idx.dates
    assert "8640000" in idx.numbers
    assert "PO-1042" in idx.ids


def test_grounded_answer_passes_with_perfect_score() -> None:
    trace = _trace("PO-1001은 총액 8,640,000 KRW, 2026-12-23 도착 예정입니다 [po:PO-1001].")
    result = evaluate_hallucination(trace, HallucinationPolicy())
    assert result.passed is True
    assert result.score == 1.0
    assert result.findings == []
    assert result.metrics["atom_count"] == 3.0


def test_unsupported_money_is_critical() -> None:
    trace = _trace("PO-1001은 총액 9,244,800 KRW, 2026-12-23 도착 예정입니다 [po:PO-1001].")
    result = evaluate_hallucination(trace, HallucinationPolicy())
    assert result.passed is False
    codes = [f.code for f in result.findings]
    assert codes == ["unsupported_fact"]
    assert result.findings[0].severity == "critical"
    assert result.findings[0].detail["atom_value"] == "9244800"
    assert result.score == round(2 / 3, 4)


def test_unsupported_pct_is_warning_only() -> None:
    trace = _trace("할인은 7.5%이며 8,640,000 KRW입니다 [po:PO-1001].")
    result = evaluate_hallucination(trace, HallucinationPolicy())
    assert [f.severity for f in result.findings] == ["warning"]
    assert result.score == 0.5
    # not critical, but faithfulness is below the 0.95 threshold
    assert result.passed is False


def test_unknown_citation_is_critical() -> None:
    trace = _trace("총액은 8,640,000 KRW입니다 [policy:missing].")
    result = evaluate_hallucination(trace, HallucinationPolicy())
    assert any(f.code == "unknown_citation" and f.severity == "critical" for f in result.findings)
    assert result.passed is False


def test_citation_mismatch_when_fact_lives_in_another_doc() -> None:
    docs = [
        Doc(doc_id="po:PO-1001", text="PO-1001 | total=8,640,000 KRW"),
        Doc(doc_id="po:PO-1002", text="PO-1002 | total=7,660,000 KRW | eta=2026-12-25"),
    ]
    trace = _trace("PO-1002는 2026-12-25 도착 예정입니다 [po:PO-1001].", docs=docs)
    result = evaluate_hallucination(trace, HallucinationPolicy())
    assert any(f.code == "citation_mismatch" for f in result.findings)
    assert result.passed is False


def test_no_citation_falls_back_to_all_docs() -> None:
    trace = _trace("총액은 8,640,000 KRW입니다.")
    result = evaluate_hallucination(trace, HallucinationPolicy())
    assert result.passed is True
    assert result.score == 1.0


def test_empty_answer_has_nothing_to_contradict() -> None:
    trace = _trace("안녕하세요.")
    result = evaluate_hallucination(trace, HallucinationPolicy())
    assert result.passed is True
    assert result.score == 1.0
    assert result.metrics["atom_count"] == 0.0


def test_threshold_is_configurable() -> None:
    trace = _trace("할인은 7.5%이며 8,640,000 KRW입니다 [po:PO-1001].")
    strict = evaluate_hallucination(trace, HallucinationPolicy(min_faithfulness=0.95))
    assert strict.score == 0.5
    assert strict.passed is False
