"""Offline deterministic adapters — zero network, zero keys, same interface as the real ones."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from evalgate.adapters.base import Completion
from evalgate.evaluators.hallucination import atom_supported, extract_atoms, index_doc, split_sentences
from evalgate.models import Doc


class OfflineLLM:
    """Echoes a deterministic, grounded completion for tests and air-gapped demos."""

    name = "offline-llm"

    def is_configured(self) -> bool:
        return True

    def complete(self, prompt: str) -> Completion:
        text = prompt.strip()
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        latency = round(40.0 + int(digest[:4], 16) % 80, 1)
        return Completion(
            text=f"[offline] {text[:120]}",
            prompt_tokens=max(1, len(text.split())),
            completion_tokens=max(1, len(text.split()[:120])),
            latency_ms=latency,
            model="offline-sim",
        )


class OfflineEvalBackend:
    """Implements Future AGI-compatible metric names with the local deterministic evaluators."""

    name = "offline-evals"

    def score(self, metric: str, output: str, context: str) -> float:
        key = metric.lower()
        if key in {"faithfulness", "hallucination", "groundedness"}:
            doc = Doc(doc_id="ctx", kind="tool_result", text=context)
            idx = index_doc(doc)
            atoms = [a for sentence in split_sentences(output) for a in extract_atoms(sentence)]
            if not atoms:
                return 1.0
            supported = sum(1 for a in atoms if atom_supported(a, idx))
            faithfulness = supported / len(atoms)
            return round(faithfulness if key != "hallucination" else 1.0 - faithfulness, 4)
        if key in {"answer_relevancy", "relevancy"}:
            tokens = set(re.findall(r"[가-힣A-Za-z0-9]{2,}", output.lower()))
            context_tokens = set(re.findall(r"[가-힣A-Za-z0-9]{2,}", context.lower()))
            if not tokens:
                return 1.0
            return round(len(tokens & context_tokens) / len(tokens), 4)
        raise ValueError(f"unsupported offline metric: {metric}")


def adapter_status() -> dict[str, Any]:
    """Report which adapters are live vs offline — used by /api/health and the CLI."""
    from evalgate.adapters.futureagi import FutureAGIAdapter
    from evalgate.adapters.llm_api import OpenAICompatibleProvider
    from evalgate.adapters.otlp import OTLPExporter

    llm = OpenAICompatibleProvider()
    futureagi = FutureAGIAdapter()
    otlp = OTLPExporter()
    return {
        "offline_mode": not (llm.is_configured() or futureagi.available() or otlp.is_configured()),
        "llm": {"name": llm.name, "configured": llm.is_configured(), "base_url": llm.base_url, "model": llm.model},
        "futureagi": futureagi.status(),
        "otlp": {"name": otlp.name, "configured": otlp.is_configured(), "endpoint": otlp.endpoint},
    }
