"""Metamorphic invariants of the touchless measure.

Each function takes a register and an event history, changes the history in one controlled
way and returns a list of violations (empty means the invariant holds). The invariants turn
the protecting rules of touchless-measure.md and the red-team findings into checks that run
against the reference oracle or against any implementation wrapped as a measure function.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from cw1kit.measure import ALL_BRANCHES, ScopeResult, StepResult, classify_steps, compute_scopes
from cw1kit.model import STEPS, Event, IntegrityError, Job

Measure = Callable[[Sequence[Job], Sequence[Event], str], list[StepResult]]
Check = Callable[[Sequence[Job], list[Event], str, random.Random, Measure], list[str]]


def _classes(rows: Sequence[StepResult]) -> dict[tuple[str, str], tuple[str, str | None]]:
    return {(r.job_key, r.step_code): (r.classification, r.touchless_actor) for r in rows}


def _touchless(rows: Sequence[StepResult]) -> int:
    return sum(1 for r in rows if r.in_target_week and r.classification == "touchless")


def _covered(rows: Sequence[StepResult]) -> int:
    return sum(1 for r in rows if r.in_target_week and r.classification in ("touchless", "manual"))


def _applicable_step(rows: Sequence[StepResult], rng: random.Random) -> StepResult | None:
    pool = [r for r in rows if r.in_target_week and r.classification != "not_applicable"]
    return rng.choice(pool) if pool else None


def _new_event(template: Event, rng: random.Random, **change: object) -> Event:
    later = template.occurred_at + timedelta(minutes=rng.randint(1, 600))
    event_id = f"{rng.getrandbits(32):08x}-0000-4000-8000-{rng.getrandbits(48):012x}"
    return replace(template, event_id=event_id, occurred_at=later, **change)  # type: ignore[arg-type]


def _blank(job: Job, step: str, actor: str, event_type: str) -> Event:
    start = datetime(
        job.cohort_date.year, job.cohort_date.month, job.cohort_date.day, 23, 0, tzinfo=UTC
    )
    return Event(
        "00000000-0000-4000-8000-000000000000",
        "0.1.0",
        event_type,
        job.job_key,
        job.company_code,
        job.product_class,
        step,
        actor,
        {"human": "role:operator", "agent": "agent:x", "system": "svc:x"}[actor],
        start,
    )


def redelivery_is_idempotent(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-01 (RT-01): delivering identical events again changes nothing."""
    again = events + rng.sample(events, k=min(len(events), 25))
    return (
        []
        if _classes(measure(jobs, again, week)) == _classes(measure(jobs, events, week))
        else ["redelivery changed a classification"]
    )


def order_does_not_matter(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-02 (RT-03): the order of the file is never an input."""
    shuffled = list(events)
    rng.shuffle(shuffled)
    same = _classes(measure(jobs, shuffled, week)) == _classes(measure(jobs, events, week))
    return [] if same else ["file order changed a classification"]


def human_work_never_raises_touchless(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-03: adding a person's work to a step never raises the touchless count."""
    base = measure(jobs, events, week)
    target = _applicable_step(base, rng)
    if target is None:
        return []
    job = next(j for j in jobs if j.job_key == target.job_key)
    extra = _blank(job, target.step_code, "human", "step.evidence")
    extra = replace(_new_event(extra, rng), evidence_reference="cw1-ref:MODEL/x")
    after = measure(jobs, events + [extra], week)
    problems = []
    if _touchless(after) > _touchless(base):
        problems.append("a human event raised the touchless count")
    if _classes(after)[(target.job_key, target.step_code)][0] != "manual":
        problems.append("a step with a human event is not manual")
    return problems


def removing_evidence_never_helps(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-04: removing a step's events never raises the touchless count or the coverage."""
    base = measure(jobs, events, week)
    pool = [r for r in base if r.in_target_week]
    if not pool:
        return []
    target = rng.choice(pool)
    kept = [e for e in events if (e.job_key, e.step_code) != (target.job_key, target.step_code)]
    after = measure(jobs, kept, week)
    problems = []
    if _touchless(after) > _touchless(base):
        problems.append("removing evidence raised the touchless count")
    if _covered(after) > _covered(base):
        problems.append("removing evidence raised the evidence coverage")
    return problems


def project_never_leaks(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-05 (R8-AC3): project jobs never change the standard scopes."""

    def standard(rows: list[ScopeResult]) -> list[ScopeResult]:
        return [r for r in rows if r.scope != "project"]

    keep = [j for j in jobs if j.product_class != "project"]
    keys = {j.job_key for j in keep}
    with_project = standard(compute_scopes(measure(jobs, events, week), week))
    without = standard(
        compute_scopes(measure(keep, [e for e in events if e.job_key in keys], week), week)
    )
    return [] if with_project == without else ["project jobs changed a standard scope"]


def branches_add_up(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-06: ALL_BRANCHES equals the sum of the company codes."""
    rows = compute_scopes(measure(jobs, events, week), week)
    problems = []
    for scope in {r.scope for r in rows}:
        parts = [r for r in rows if r.scope == scope and r.company_code != ALL_BRANCHES]
        total = next(r for r in rows if r.scope == scope and r.company_code == ALL_BRANCHES)
        for name in ("applicable_steps", "touchless", "manual", "unknown", "not_applicable"):
            if sum(getattr(p, name) for p in parts) != getattr(total, name):
                problems.append(f"{scope}.{name} does not add up")
    return problems


def relabeling_reasons_changes_nothing(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-07 (RT-15): renaming reason codes under a new set version changes no class."""
    relabeled = [
        replace(e, reason_code=f"X{e.reason_code}"[:32], reason_set_version="MODEL-RS-2")
        if e.reason_code
        else e
        for e in events
    ]
    same = _classes(measure(jobs, relabeled, week)) == _classes(measure(jobs, events, week))
    return [] if same else ["renaming reason codes changed a classification"]


def event_times_never_move_a_job(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-08 (RT-05, A-04): shifting every event by a week never moves a job between weeks."""
    shifted = [replace(e, occurred_at=e.occurred_at + timedelta(days=7)) for e in events]
    before = {(r.job_key, r.step_code): r.in_target_week for r in measure(jobs, events, week)}
    after = {(r.job_key, r.step_code): r.in_target_week for r in measure(jobs, shifted, week)}
    return [] if before == after else ["event times moved a job between weeks"]


def denominator_is_whole(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-09 (RT-16, RT-20): every job has eight steps; applicable = touchless + manual + unknown."""
    rows = measure(jobs, events, week)
    problems = []
    if len(rows) != len(jobs) * len(STEPS):
        problems.append("a job does not contribute exactly eight steps")
    for r in compute_scopes(rows, week):
        if r.applicable_steps != r.touchless + r.manual + r.unknown:
            problems.append(f"{r.company_code}/{r.scope}: denominator does not add up")
        if r.touchless_rate_pct is not None and not 0 <= r.touchless_rate_pct <= 100:
            problems.append(f"{r.company_code}/{r.scope}: rate out of bounds")
    return problems


def human_work_keeps_scope(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-10 (RT-12): a later not-applicable decision never removes a step a person worked on."""
    base = measure(jobs, events, week)
    manual = [r for r in base if r.in_target_week and r.classification == "manual"]
    if not manual:
        return []
    target = rng.choice(manual)
    job = next(j for j in jobs if j.job_key == target.job_key)
    late = _new_event(_blank(job, target.step_code, "system", "step.applicable"), rng)
    late = replace(late, applicable=False, rule_version="MODEL-SCOPE-9")
    after = _classes(measure(jobs, events + [late], week))[(target.job_key, target.step_code)]
    return [] if after[0] == "manual" else ["a late scope decision removed a manual step"]


def blocking_hold_is_not_released_by_a_bare_completion(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-11 (RT-18): a system completion after a blocking exception does not make it touchless."""
    rows = [r for r in measure(jobs, events, week) if r.in_target_week]
    if not rows:
        return []
    target = rng.choice(rows)
    job = next(j for j in jobs if j.job_key == target.job_key)
    hold = replace(
        _new_event(_blank(job, target.step_code, "system", "step.exception"), rng),
        reason_code="MODEL-06",
        reason_set_version="MODEL-RS-1",
        reason_family="compliance_hold",
        blocking=True,
    )
    done = replace(
        _new_event(hold, rng),
        event_type="step.completed",
        reason_code=None,
        reason_set_version=None,
        reason_family=None,
        blocking=None,
    )
    after = _classes(measure(jobs, events + [hold, done], week))[(target.job_key, target.step_code)]
    return [] if after[0] != "touchless" else ["a bare completion released a blocking hold"]


def conflicting_redelivery_is_refused(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-12 (RT-02): the same event_id with a different body is an integrity error."""
    humans = [e for e in events if e.actor_type == "human" and e.event_type == "step.completed"]
    if not humans:
        return []
    forged = replace(
        rng.choice(humans),
        actor_type="agent",
        actor_id="agent:x",
        reason_code=None,
        reason_set_version=None,
        reason_family=None,
    )
    try:
        measure(jobs, events + [forged], week)
    except IntegrityError:
        return []
    return ["a conflicting redelivery was accepted"]


def corrections_never_raise_touchless(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-13 (RT-07, RT-08, decision P-03): a correction never raises the touchless count.

    A step that would be touchless once the voided events are taken out keeps its class
    before the correction and carries the correction_upgrade flag.
    """
    rows = measure(jobs, events, week)
    raw = measure(jobs, [e for e in events if e.event_type != "step.corrected"], week)
    voided = {e.corrects_event_id for e in events if e.event_type == "step.corrected"}
    applied = _classes(
        measure(
            jobs,
            [e for e in events if e.event_type != "step.corrected" and e.event_id not in voided],
            week,
        )
    )
    problems = []
    if _touchless(rows) > _touchless(raw):
        problems.append("a correction raised the touchless count")
    for r in rows:
        after = applied[(r.job_key, r.step_code)][0]
        held = (after == "touchless" and r.classification != "touchless") or (
            after == "not_applicable" and r.classification in ("manual", "unknown")
        )
        if held and not r.correction_upgrade:
            problems.append(f"{r.job_key}/{r.step_code}: unreported correction upgrade")
    return problems


def absent_work_is_never_evidence(
    jobs: Sequence[Job], events: list[Event], week: str, rng: random.Random, measure: Measure
) -> list[str]:
    """I-14 (RT-17): a step whose events are all removed is unknown, never manual or touchless."""
    rows = [r for r in measure(jobs, events, week) if r.in_target_week]
    if not rows:
        return []
    target = rng.choice(rows)
    key = (target.job_key, target.step_code)
    kept = [e for e in events if (e.job_key, e.step_code) != key]
    after = _classes(measure(jobs, kept, week))[key][0]
    return [] if after == "unknown" else [f"a step without events is {after}"]


ALL: tuple[Check, ...] = (
    redelivery_is_idempotent,
    order_does_not_matter,
    human_work_never_raises_touchless,
    removing_evidence_never_helps,
    project_never_leaks,
    branches_add_up,
    relabeling_reasons_changes_nothing,
    event_times_never_move_a_job,
    denominator_is_whole,
    human_work_keeps_scope,
    blocking_hold_is_not_released_by_a_bare_completion,
    conflicting_redelivery_is_refused,
    corrections_never_raise_touchless,
    absent_work_is_never_evidence,
)


def run_all(
    jobs: Sequence[Job],
    events: list[Event],
    week: str,
    seed: int,
    measure: Measure = classify_steps,
) -> dict[str, list[str]]:
    """Run every invariant once; return the violations by invariant name."""
    rng = random.Random(seed)
    return {check.__name__: check(jobs, events, week, rng, measure) for check in ALL}
