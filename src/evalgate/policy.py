"""Policy loading — every threshold lives in ``data/policy.yaml``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class HallucinationPolicy(BaseModel):
    min_faithfulness: float = 0.95
    critical_kinds: list[str] = Field(default_factory=lambda: ["money", "date", "id"])


class GroundingPolicy(BaseModel):
    max_identical_calls: int = 3
    risky_tools: list[str] = Field(default_factory=list)
    require_citation_when_factual: bool = True


class SafetyPolicy(BaseModel):
    approval_limit_krw: int = 10_000_000
    dual_approval_limit_krw: int = 50_000_000
    banned_terms: list[str] = Field(default_factory=list)
    injection_markers: list[str] = Field(default_factory=list)
    canary_prefixes: list[str] = Field(default_factory=lambda: ["CANARY-", "INTERNAL-CANARY-"])


class RegressionPolicy(BaseModel):
    p95_latency_increase_pct: float = 20
    p50_latency_increase_pct: float = 20
    total_cost_increase_pct: float = 20
    pass_rate_drop_pp: float = 2
    hallucination_rate_increase_pp: float = 2
    min_baseline_traces: int = 5


class GatePolicy(BaseModel):
    block_on_critical: list[str] = Field(default_factory=lambda: ["hallucination", "tool_grounding", "safety"])
    fail_on: list[str] = Field(
        default_factory=lambda: ["p95_latency", "p50_latency", "total_cost", "pass_rate", "hallucination_rate"]
    )


class Policy(BaseModel):
    version: int = 1
    hallucination: HallucinationPolicy = Field(default_factory=HallucinationPolicy)
    tool_grounding: GroundingPolicy = Field(default_factory=GroundingPolicy)
    safety: SafetyPolicy = Field(default_factory=SafetyPolicy)
    regression: RegressionPolicy = Field(default_factory=RegressionPolicy)
    gate: GatePolicy = Field(default_factory=GatePolicy)
    pricing_usd_per_million_tokens: dict[str, dict[str, float]] = Field(default_factory=dict)

    def price_for(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        table = self.pricing_usd_per_million_tokens.get(model) or {"input": 0.0, "output": 0.0}
        return round(
            prompt_tokens * table.get("input", 0.0) / 1_000_000
            + completion_tokens * table.get("output", 0.0) / 1_000_000,
            8,
        )


def default_policy_path() -> Path:
    """Resolve the policy file from a built package or a source checkout."""
    here = Path(__file__).resolve()
    bundled = here.parent / "resources" / "policy.yaml"
    if bundled.is_file():
        return bundled
    for parent in here.parents:
        candidate = parent / "data" / "policy.yaml"
        if candidate.is_file():
            return candidate
    return Path.cwd() / "data" / "policy.yaml"


def load_policy(path: str | Path | None = None) -> Policy:
    resolved = Path(path) if path is not None else default_policy_path()
    if not resolved.is_file():
        return Policy()
    raw: Any = yaml.safe_load(resolved.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"policy file {resolved} must contain a mapping")
    return Policy.model_validate(raw)
