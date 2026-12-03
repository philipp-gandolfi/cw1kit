"""Metamorphic invariants on seeded synthetic histories (touchless-measure.md, red team)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from cw1kit import invariants, synth

ROOT = Path(__file__).resolve().parents[1]
SEEDS = range(1, 151)


@pytest.mark.parametrize("seed", SEEDS)
def test_every_invariant_holds(seed: int) -> None:
    jobs, events = synth.histories(seed, 10)
    violations = {k: v for k, v in invariants.run_all(jobs, events, "2026-W49", seed).items() if v}
    assert violations == {}


def test_synthetic_histories_are_valid_under_the_schema() -> None:
    schema = json.loads((ROOT / "contract" / "step-event.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    for seed in range(1, 21):
        _, events = synth.histories(seed, 10)
        for event in events:
            assert list(validator.iter_errors(event.to_dict())) == []


def test_histories_are_reproducible() -> None:
    assert synth.histories(7, 5) == synth.histories(7, 5)


def test_hypothesis_seeds_when_installed() -> None:
    hypothesis = pytest.importorskip("hypothesis")
    strategies = pytest.importorskip("hypothesis.strategies")

    @hypothesis.settings(max_examples=60, deadline=None)  # type: ignore[untyped-decorator, unused-ignore]
    @hypothesis.given(strategies.integers(min_value=0, max_value=10**6))  # type: ignore[untyped-decorator, unused-ignore]
    def run(seed: int) -> None:
        jobs, events = synth.histories(seed, 8)
        assert not any(invariants.run_all(jobs, events, "2026-W49", seed).values())

    run()
