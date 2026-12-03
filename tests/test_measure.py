"""The reference oracle reproduces the golden expected files exactly (R6-AC1 to R6-AC6)."""

from __future__ import annotations

import csv
from dataclasses import replace
from pathlib import Path

import pytest

from cw1kit import diff
from cw1kit.measure import (
    check_register,
    classify_steps,
    compute_scopes,
    write_scopes_csv,
    write_steps_csv,
)
from cw1kit.model import Event, IntegrityError, Job, dedupe, load_events, load_jobs

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden"
WEEK = "2026-W49"


@pytest.fixture(scope="module")
def data() -> tuple[list[Job], list[Event]]:
    return load_jobs(GOLDEN / "jobs.csv"), load_events(GOLDEN / "events.jsonl")


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_steps_match_golden_except_case_ref(
    data: tuple[list[Job], list[Event]], tmp_path: Path
) -> None:
    jobs, events = data
    out = tmp_path / "steps.csv"
    write_steps_csv(classify_steps(jobs, events, WEEK), out)
    mine, golden = _rows(out), _rows(GOLDEN / "expected-step-classification.csv")
    assert len(mine) == len(golden) == 128
    for a, b in zip(mine, golden, strict=True):
        assert {k: v for k, v in a.items() if k != "case_ref"} == {
            k: v for k, v in b.items() if k != "case_ref"
        }


def test_scopes_match_golden_byte_for_byte(
    data: tuple[list[Job], list[Event]], tmp_path: Path
) -> None:
    jobs, events = data
    out = tmp_path / "scopes.csv"
    write_scopes_csv(compute_scopes(classify_steps(jobs, events, WEEK), WEEK), out)
    assert out.read_bytes() == (GOLDEN / "expected-rates.csv").read_bytes()


def test_parallel_run_against_golden_passes(data: tuple[list[Job], list[Event]]) -> None:
    jobs, events = data
    cases = {
        (r["job_key"], r["step_code"]): r["case_ref"]
        for r in _rows(GOLDEN / "expected-step-classification.csv")
    }
    oracle = [
        replace(s, case_ref=cases[(s.job_key, s.step_code)])
        for s in classify_steps(jobs, events, WEEK)
    ]
    verdict = diff.parallel_run_verdict(
        diff.compare_steps(GOLDEN / "expected-step-classification.csv", oracle)
    )
    assert verdict.status == "PASS"


def test_round_trip_of_every_golden_event(data: tuple[list[Job], list[Event]]) -> None:
    _, events = data
    for event in events:
        assert Event.from_dict(event.to_dict()) == event


def test_identical_redelivery_is_dropped_and_conflict_refused(
    data: tuple[list[Job], list[Event]],
) -> None:
    _, events = data
    assert len(dedupe(events + events[:5])) == len(events)
    forged = replace(events[0], actor_id="svc:forged")
    with pytest.raises(IntegrityError):
        dedupe(events + [forged])


def test_register_check_reports_relabels_and_strangers(data: tuple[list[Job], list[Event]]) -> None:
    jobs, events = data
    assert check_register(jobs, events) == check_register(jobs, events).__class__((), (), ())
    relabeled = replace(
        events[0], product_class="project" if events[0].product_class != "project" else "other"
    )
    stranger = replace(events[1], job_key="J-MODEL-9999")
    result = check_register(jobs, [relabeled, stranger])
    assert result.class_mismatches == (relabeled.job_key,)
    assert result.unregistered_jobs == ("J-MODEL-9999",)


def test_late_scope_decision_cannot_remove_human_work(data: tuple[list[Job], list[Event]]) -> None:
    jobs, events = data
    human = next(e for e in events if e.job_key == "J-MODEL-0002" and e.step_code == "rate")
    late = replace(
        human,
        event_id="11111111-1111-4111-8111-111111111111",
        event_type="step.applicable",
        actor_type="system",
        actor_id="svc:rules",
        applicable=False,
        rule_version="MODEL-SCOPE-9",
        reason_code=None,
        reason_set_version=None,
        reason_family=None,
        source_lane=None,
    )
    rows = {(r.job_key, r.step_code): r for r in classify_steps(jobs, events + [late], WEEK)}
    assert rows[("J-MODEL-0002", "rate")].classification == "manual"


def test_bare_completion_does_not_release_a_blocking_hold(
    data: tuple[list[Job], list[Event]],
) -> None:
    jobs, events = data
    hold = next(e for e in events if e.job_key == "J-MODEL-0009" and e.step_code == "customs_data")
    done = replace(
        hold,
        event_id="22222222-2222-4222-8222-222222222222",
        event_type="step.completed",
        reason_code=None,
        reason_set_version=None,
        reason_family=None,
        blocking=None,
    )
    rows = {(r.job_key, r.step_code): r for r in classify_steps(jobs, events + [done], WEEK)}
    assert rows[("J-MODEL-0009", "customs_data")].classification == "unknown"
    assert rows[("J-MODEL-0009", "customs_data")].open_exception is True
