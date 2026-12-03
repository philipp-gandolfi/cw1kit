"""The invariants catch deliberately broken measures (mutation self-test of the suite)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace

import pytest

from cw1kit import invariants, synth
from cw1kit.measure import StepResult, classify_steps
from cw1kit.model import Event, Job

Measure = Callable[[Sequence[Job], Sequence[Event], str], list[StepResult]]


def ignores_human_evidence(
    jobs: Sequence[Job], events: Sequence[Event], week: str
) -> list[StepResult]:
    kept = [e for e in events if not (e.event_type == "step.evidence" and e.actor_type == "human")]
    return classify_steps(jobs, kept, week)


def last_write_wins(jobs: Sequence[Job], events: Sequence[Event], week: str) -> list[StepResult]:
    latest = {e.event_id: e for e in events}
    return classify_steps(jobs, list(latest.values()), week)


def bare_completion_releases_hold(
    jobs: Sequence[Job], events: Sequence[Event], week: str
) -> list[StepResult]:
    return classify_steps(
        jobs, [replace(e, blocking=False) if e.blocking else e for e in events], week
    )


def late_scope_removes_human_work(
    jobs: Sequence[Job], events: Sequence[Event], week: str
) -> list[StepResult]:
    out_of_scope = {(e.job_key, e.step_code) for e in events if e.applicable is False}
    kept = [
        e
        for e in events
        if not ((e.job_key, e.step_code) in out_of_scope and e.actor_type == "human")
    ]
    return classify_steps(jobs, kept, week)


def project_folded_into_standard(
    jobs: Sequence[Job], events: Sequence[Event], week: str
) -> list[StepResult]:
    rows = classify_steps(jobs, events, week)
    return [
        replace(r, product_class="general_cargo") if r.product_class == "project" else r
        for r in rows
    ]


def absent_counted_as_manual(
    jobs: Sequence[Job], events: Sequence[Event], week: str
) -> list[StepResult]:
    rows = classify_steps(jobs, events, week)
    return [
        replace(r, classification="manual") if r.classification == "unknown" else r for r in rows
    ]


def corrections_raise_the_rate(
    jobs: Sequence[Job], events: Sequence[Event], week: str
) -> list[StepResult]:
    voided = {e.corrects_event_id for e in events if e.event_type == "step.corrected"}
    kept = [e for e in events if e.event_type != "step.corrected" and e.event_id not in voided]
    return classify_steps(jobs, kept, week)


MUTANTS: dict[str, tuple[Measure, str]] = {
    "corrections_raise_the_rate": (corrections_raise_the_rate, "corrections_never_raise_touchless"),
    "ignores_human_evidence": (ignores_human_evidence, "human_work_never_raises_touchless"),
    "last_write_wins": (last_write_wins, "conflicting_redelivery_is_refused"),
    "bare_completion_releases_hold": (
        bare_completion_releases_hold,
        "blocking_hold_is_not_released_by_a_bare_completion",
    ),
    "late_scope_removes_human_work": (late_scope_removes_human_work, "human_work_keeps_scope"),
    "project_folded_into_standard": (project_folded_into_standard, "project_never_leaks"),
    "absent_counted_as_manual": (absent_counted_as_manual, "absent_work_is_never_evidence"),
}


@pytest.mark.parametrize("name", sorted(MUTANTS))
def test_each_mutant_is_caught_by_its_invariant(name: str) -> None:
    mutant, expected = MUTANTS[name]
    caught = set()
    for seed in range(1, 81):
        jobs, events = synth.histories(seed, 10)
        for check, problems in invariants.run_all(jobs, events, "2026-W49", seed, mutant).items():
            if problems:
                caught.add(check)
    assert expected in caught


def test_the_reference_oracle_survives_the_same_runs() -> None:
    for seed in range(1, 81):
        jobs, events = synth.histories(seed, 10)
        assert not any(invariants.run_all(jobs, events, "2026-W49", seed).values())
