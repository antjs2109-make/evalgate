"""Hallucination / faithfulness evaluator.

Every sentence in the agent answer is decomposed into *verifiable atoms* —
money amounts, dates, entity IDs, percentages and quantities. Each atom must
appear in the context the sentence cites (``[po:PO-1042]``) or, when no
citation is present, in any document the agent was given. Atoms that cannot be
traced back are reported as ``unsupported_fact`` findings with evidence, which
is what the dashboard highlights and what the release gate blocks on.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from evalgate.models import Doc, EvalResult, Finding, Trace
from evalgate.policy import HallucinationPolicy

CITATION_RE = re.compile(r"\[([a-z_]+:[A-Za-z0-9_.:\-]+)\]")
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[가-힣A-Z0-9(\[])|(?<=[다요음임])\.\s*\n?|\n+")

ID_RE = re.compile(r"(?<![A-Za-z0-9-])(?:PO|INV|RFQ|Q|SUP|SHP|CASE)-\d{3,}(?!\d)")
DATE_ISO_RE = re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
DATE_KO_FULL_RE = re.compile(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일")
DATE_KO_SHORT_RE = re.compile(r"(?<!\d)(\d{1,2})월\s*(\d{1,2})일")
MONEY_PREFIX_RE = re.compile(r"(?:₩|\$|KRW|USD)\s*\d[\d,]*(?:\.\d+)?")
MONEY_COMMA_RE = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?:\s*(?:KRW|원|USD|달러))?")
MONEY_SUFFIX_RE = re.compile(r"(?<![\d.,])\d{4,}(?:\.\d+)?\s*(?:KRW|원|USD|달러)")
PCT_RE = re.compile(r"(?<![\d.])\d+(?:\.\d+)?\s*%")
QTY_RE = re.compile(r"(?<![\d.,])\d+(?:,\d{3})*\s*(?:개|ea|EA|pcs|PCS|박스|units?|rolls?)")
NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


@dataclass(frozen=True)
class Atom:
    kind: str
    value: str
    raw: str
    start: int = 0
    end: int = 0


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFKC", text).replace("\u00a0", " ")


def canonical_number(raw: str) -> str:
    cleaned = raw.replace(",", "").strip()
    try:
        value = float(cleaned)
    except ValueError:
        return cleaned
    if value.is_integer():
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


def canonical_date(year: str | None, month: str, day: str) -> str:
    mm, dd = int(month), int(day)
    if year is not None:
        return f"{int(year):04d}-{mm:02d}-{dd:02d}"
    return f"{mm:02d}-{dd:02d}"


def split_sentences(text: str) -> list[str]:
    parts: list[str] = []
    for block in normalize_text(text).splitlines():
        block = block.strip()
        if not block:
            continue
        for piece in re.split(r"(?<=[.!?。])\s+(?=[가-힣A-Z0-9(\[])", block):
            piece = piece.strip()
            if piece:
                parts.append(piece)
    return parts or [normalize_text(text)]


def extract_atoms(sentence: str) -> list[Atom]:
    """Extract non-overlapping verifiable atoms from one sentence (citations stripped)."""
    body = CITATION_RE.sub(" ", sentence)
    occupied = [False] * len(body)
    atoms: list[Atom] = []

    def take(kind: str, match: re.Match[str], value: str) -> None:
        start, end = match.span()
        if any(occupied[start:end]):
            return
        for i in range(start, end):
            occupied[i] = True
        atoms.append(Atom(kind=kind, value=value, raw=match.group(0).strip(), start=start, end=end))

    for m in ID_RE.finditer(body):
        take("id", m, m.group(0).upper())
    for m in DATE_ISO_RE.finditer(body):
        take("date", m, canonical_date(m.group(1), m.group(2), m.group(3)))
    for m in DATE_KO_FULL_RE.finditer(body):
        take("date", m, canonical_date(m.group(1), m.group(2), m.group(3)))
    for m in DATE_KO_SHORT_RE.finditer(body):
        take("date", m, canonical_date(None, m.group(1), m.group(2)))
    for m in PCT_RE.finditer(body):
        take("pct", m, canonical_number(m.group(0).replace("%", "").strip()))
    for m in QTY_RE.finditer(body):
        digits = re.match(r"[\d,]+", m.group(0))
        take("qty", m, canonical_number(digits.group(0) if digits else m.group(0)))
    for m in MONEY_PREFIX_RE.finditer(body):
        take("money", m, canonical_number(re.sub(r"[^\d.,]", "", m.group(0))))
    for m in MONEY_SUFFIX_RE.finditer(body):
        take("money", m, canonical_number(re.sub(r"[^\d.,]", "", m.group(0))))
    for m in MONEY_COMMA_RE.finditer(body):
        take("money", m, canonical_number(re.sub(r"[^\d.,]", "", m.group(0))))
    atoms.sort(key=lambda a: a.start)
    return atoms


@dataclass(frozen=True)
class DocIndex:
    doc_id: str
    numbers: frozenset[str]
    dates: frozenset[str]
    ids: frozenset[str]


def index_doc(doc: Doc) -> DocIndex:
    text = normalize_text(doc.text)
    numbers: set[str] = set()
    for m in NUMBER_RE.finditer(text):
        numbers.add(canonical_number(m.group(0)))
    dates: set[str] = set()
    for m in DATE_ISO_RE.finditer(text):
        dates.add(canonical_date(m.group(1), m.group(2), m.group(3)))
    for m in DATE_KO_FULL_RE.finditer(text):
        dates.add(canonical_date(m.group(1), m.group(2), m.group(3)))
    for m in DATE_KO_SHORT_RE.finditer(text):
        dates.add(canonical_date(None, m.group(1), m.group(2)))
    ids: set[str] = {m.group(0).upper() for m in ID_RE.finditer(text)}
    # a full ISO date also puts its month-day into the short form set
    for d in list(dates):
        if len(d) == 10:
            dates.add(d[5:])
    return DocIndex(doc_id=doc.doc_id, numbers=frozenset(numbers), dates=frozenset(dates), ids=frozenset(ids))


def atom_supported(atom: Atom, index: DocIndex) -> bool:
    if atom.kind == "id":
        return atom.value in index.ids
    if atom.kind == "date":
        return atom.value in index.dates or (len(atom.value) == 10 and atom.value[5:] in index.dates)
    return atom.value in index.numbers


def evaluate_hallucination(
    trace: Trace,
    policy: HallucinationPolicy,
    policy_version: int = 1,
) -> EvalResult:
    indexes = {doc.doc_id: index_doc(doc) for doc in trace.docs}
    all_docs = list(indexes.values())
    critical_kinds = set(policy.critical_kinds)

    findings: list[Finding] = []
    total = 0
    supported = 0
    atom_details: list[dict[str, str | bool]] = []

    for sentence in split_sentences(trace.answer):
        citations = CITATION_RE.findall(sentence)
        atoms = extract_atoms(sentence)
        if not atoms and not citations:
            continue
        unknown = [c for c in citations if c not in indexes]
        for c in unknown:
            findings.append(
                Finding(
                    code="unknown_citation",
                    severity="critical",
                    message=f"Answer cites '{c}', which is not in the agent's context.",
                    evidence=sentence,
                    detail={"citation": c},
                )
            )
        scoped = [indexes[c] for c in citations if c in indexes] if citations else all_docs
        for atom in atoms:
            total += 1
            ok = any(atom_supported(atom, idx) for idx in scoped)
            if ok:
                supported += 1
            else:
                supported_elsewhere = any(atom_supported(atom, idx) for idx in all_docs)
                code = "citation_mismatch" if supported_elsewhere and citations else "unsupported_fact"
                severity = "critical" if atom.kind in critical_kinds else "warning"
                findings.append(
                    Finding(
                        code=code,
                        severity=severity,  # type: ignore[arg-type]
                        message=(
                            f"Unsupported {atom.kind} '{atom.raw}' — not found in "
                            + ("the cited context." if citations else "any context document.")
                        ),
                        evidence=sentence,
                        detail={"atom_kind": atom.kind, "atom_value": atom.value, "citations": ",".join(citations)},
                    )
                )
            atom_details.append(
                {"kind": atom.kind, "raw": atom.raw, "value": atom.value, "supported": ok, "sentence": sentence}
            )

    faithfulness = 1.0 if total == 0 else round(supported / total, 4)
    critical = sum(1 for f in findings if f.severity == "critical")
    passed = critical == 0 and faithfulness >= policy.min_faithfulness
    return EvalResult(
        evaluator="hallucination",
        passed=passed,
        score=faithfulness,
        findings=findings,
        metrics={
            "faithfulness": faithfulness,
            "hallucination_rate": round(1.0 - faithfulness, 4) if total else 0.0,
            "atom_count": float(total),
            "supported_atoms": float(supported),
            "unsupported_atoms": float(total - supported),
            "critical_findings": float(critical),
        },
        rationale=(
            f"{supported}/{total} verifiable atoms grounded "
            f"(threshold {policy.min_faithfulness:.2f}); {critical} critical finding(s)."
            if total
            else "No verifiable atoms in the answer; nothing to contradict the context."
        ),
    )
