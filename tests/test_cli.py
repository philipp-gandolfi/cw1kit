"""Smoke tests of the command line on the golden data."""

from __future__ import annotations

from pathlib import Path

from cw1kit.cli import main

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden"


def test_validate_golden_events() -> None:
    assert (
        main(
            [
                "validate",
                str(GOLDEN / "events.jsonl"),
                "--schema",
                str(ROOT / "contract" / "step-event.schema.json"),
            ]
        )
        == 0
    )


def test_measure_writes_the_golden_rates(tmp_path: Path) -> None:
    steps, scopes = tmp_path / "s.csv", tmp_path / "r.csv"
    assert (
        main(
            [
                "measure",
                "--jobs",
                str(GOLDEN / "jobs.csv"),
                "--events",
                str(GOLDEN / "events.jsonl"),
                "--week",
                "2026-W49",
                "--out-steps",
                str(steps),
                "--out-scopes",
                str(scopes),
            ]
        )
        == 0
    )
    assert scopes.read_bytes() == (GOLDEN / "expected-rates.csv").read_bytes()


def test_compat_same_schema_needs_no_bump() -> None:
    schema = str(ROOT / "contract" / "step-event.schema.json")
    assert main(["compat", schema, schema, "--old-version", "0.1.0", "--new-version", "0.1.0"]) == 0


def test_props_runs_clean() -> None:
    assert main(["props", "--runs", "20", "--jobs", "8"]) == 0
