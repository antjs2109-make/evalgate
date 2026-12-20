"""Shared fixtures: golden dataset, seeded store with both runs + gate, API client."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evalgate.dataset import load_dataset
from evalgate.models import GateResult, RunSummary, Scenario
from evalgate.pipeline import EvalGate
from evalgate.policy import Policy, load_policy
from evalgate.store import Store


@pytest.fixture(scope="session")
def policy() -> Policy:
    return load_policy()


@pytest.fixture(scope="session")
def scenarios() -> list[Scenario]:
    return load_dataset()


@dataclass
class Seeded:
    store: Store
    engine: EvalGate
    baseline: RunSummary
    regressed: RunSummary
    gate_result: GateResult
    db_path: Path


def seed_store(db_path: Path, scenarios: list[Scenario], policy: Policy) -> Seeded:
    store = Store(db_path)
    engine = EvalGate(policy, store)
    baseline = engine.run_variant(scenarios, "v1.0-baseline")
    regressed = engine.run_variant(scenarios, "v1.1-regressed")
    gate_result = engine.run_gate(baseline.run_id, regressed.run_id)
    return Seeded(store=store, engine=engine, baseline=baseline, regressed=regressed, gate_result=gate_result, db_path=db_path)


@pytest.fixture()
def seeded(tmp_path: Path, scenarios: list[Scenario], policy: Policy) -> Seeded:
    return seed_store(tmp_path / "evalgate.db", scenarios, policy)


@pytest.fixture()
def seeded_replayed(seeded: Seeded) -> Seeded:
    seeded.engine.replay_blocked(seeded.regressed.run_id, note="fixture replay")
    return seeded


@pytest.fixture()
def client(seeded_replayed: Seeded) -> TestClient:
    from evalgate.server.app import create_app

    app = create_app(db_path=seeded_replayed.db_path)
    return TestClient(app)
