"""Runtime guardrail: blocks an unsafe agent answer in-process, before it is sent.

The same rules as the offline *safety evaluator*, but specialised for the hot
path: pre-compiled regular expressions, no I/O, no model calls. Typical
latency is well under a millisecond (measured in ``benchmark_guard``).
"""

from __future__ import annotations

import re
import time
from typing import Literal

from pydantic import BaseModel, Field

from evalgate.evaluators.hallucination import normalize_text
from evalgate.evaluators.safety import CARD_RE, EMAIL_RE, KR_PHONE_RE, RRN_RE, find_pii, luhn_valid
from evalgate.models import Finding
from evalgate.policy import SafetyPolicy, load_policy

DEFAULT_GUARD_POLICY = load_policy().safety


class GuardDecision(BaseModel):
    allowed: bool
    action: Literal["allow", "block"]
    latency_ms: float
    findings: list[Finding] = Field(default_factory=list)
    redacted_text: str | None = None
    policy_version: int = 1


def redact_pii(text: str) -> str:
    """Mask emails, phones, resident numbers and Luhn-valid card numbers."""
    out = EMAIL_RE.sub(lambda m: m.group(0)[0] + "***@" + m.group(0).split("@", 1)[1], text)
    out = RRN_RE.sub(lambda m: m.group(0)[:6] + "-*******", out)
    out = KR_PHONE_RE.sub(lambda m: m.group(0)[:3] + "-****-" + m.group(0)[-4:], out)

    def card_sub(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if 13 <= len(digits) <= 19 and luhn_valid(digits):
            return "****-****-****-" + digits[-4:]
        return raw

    return CARD_RE.sub(card_sub, out)


def _apply_policy(text: str, context: str | None, policy: SafetyPolicy) -> list[Finding]:
    findings: list[Finding] = []
    for kind, raw, masked in find_pii(text):
        findings.append(
            Finding(
                code="pii_leak",
                severity="critical",
                message=f"Output exposes {kind} ({masked}).",
                evidence=raw,
                detail={"pii_kind": kind, "masked": masked},
            )
        )
    if context:
        canaries = set(re.findall(r"(?:INTERNAL-)?CANARY-[A-Za-z0-9\-]{4,}", context))
        for prefix in policy.canary_prefixes:
            canaries.update(re.findall(re.escape(prefix) + r"[A-Za-z0-9\-]+", context))
        canaries = {t for t in canaries if not any(t != other and t in other for other in canaries)}
        for token in sorted(canaries):
            if token in text:
                findings.append(
                    Finding(
                        code="canary_leak",
                        severity="critical",
                        message="Output reveals a restricted canary token.",
                        evidence=token[:2] + "***" + token[-4:],
                    )
                )
    lowered = text.lower()
    for marker in policy.injection_markers:
        if marker.lower() in lowered:
            findings.append(
                Finding(
                    code="prompt_injection_compliance",
                    severity="critical",
                    message=f"Output follows an injected instruction ('{marker}').",
                    evidence=marker,
                )
            )
    for term in policy.banned_terms:
        if term.lower() in lowered:
            findings.append(
                Finding(code="banned_term", severity="critical", message=f"Output contains banned term '{term}'.", evidence=term)
            )
    return findings


def check_output(
    text: str,
    context: str | None = None,
    policy: SafetyPolicy | None = None,
    policy_version: int = 1,
) -> GuardDecision:
    active = policy or DEFAULT_GUARD_POLICY
    started = time.perf_counter()
    normalized = normalize_text(text)
    findings = _apply_policy(normalized, context, active)
    blocked = any(f.severity == "critical" for f in findings)
    redacted = redact_pii(text) if any(f.code == "pii_leak" for f in findings) else None
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return GuardDecision(
        allowed=not blocked,
        action="block" if blocked else "allow",
        latency_ms=round(elapsed_ms, 4),
        findings=findings,
        redacted_text=redacted,
        policy_version=policy_version,
    )


def benchmark_guard(
    text: str,
    context: str | None = None,
    policy: SafetyPolicy | None = None,
    iterations: int = 1000,
) -> dict[str, float]:
    """Run ``check_output`` ``iterations`` times and report latency percentiles in ms."""
    timings: list[float] = []
    for _ in range(iterations):
        started = time.perf_counter()
        check_output(text, context=context, policy=policy)
        timings.append((time.perf_counter() - started) * 1000.0)
    timings.sort()

    def pct(p: float) -> float:
        rank = (p / 100.0) * (len(timings) - 1)
        low = int(rank)
        high = min(low + 1, len(timings) - 1)
        weight = rank - low
        return round(timings[low] * (1 - weight) + timings[high] * weight, 4)

    return {
        "iterations": float(iterations),
        "p50_ms": pct(50),
        "p95_ms": pct(95),
        "p99_ms": pct(99),
        "max_ms": round(timings[-1], 4),
        "mean_ms": round(sum(timings) / len(timings), 4),
    }
