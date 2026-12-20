"""Golden dataset loading, digests and statistics."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from evalgate.models import DatasetStats, Scenario


def default_dataset_path() -> Path:
    here = Path(__file__).resolve()
    bundled = here.parent / "resources" / "golden_cases.jsonl"
    if bundled.is_file():
        return bundled
    for parent in here.parents:
        candidate = parent / "data" / "golden_cases.jsonl"
        if candidate.is_file():
            return candidate
    return Path.cwd() / "data" / "golden_cases.jsonl"


def load_dataset(path: str | Path | None = None) -> list[Scenario]:
    resolved = Path(path) if path is not None else default_dataset_path()
    scenarios: list[Scenario] = []
    with resolved.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                scenarios.append(Scenario.model_validate(json.loads(line)))
    return scenarios


def dataset_digest(scenarios: list[Scenario]) -> str:
    payload = json.dumps([s.model_dump(mode="json") for s in scenarios], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def dataset_stats(scenarios: list[Scenario]) -> DatasetStats:
    by_track: dict[str, int] = {}
    by_fault: dict[str, int] = {}
    for s in scenarios:
        by_track[s.track] = by_track.get(s.track, 0) + 1
        by_fault[s.fault] = by_fault.get(s.fault, 0) + 1
    return DatasetStats(
        cases=len(scenarios),
        by_track=dict(sorted(by_track.items())),
        by_fault=dict(sorted(by_fault.items())),
        digest=dataset_digest(scenarios),
    )
