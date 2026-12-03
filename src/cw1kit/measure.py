"""Reference oracle for the touchless measure (measurement/touchless-measure.md, R6).

The definition in executable form. An implementation conforms when it reproduces
tests/golden/expected-step-classification.csv and expected-rates.csv from the same
inputs. This module measures; it does not build anything in CargoWise.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, fields
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from cw1kit.model import SCOPES, STEPS, WORK_TYPES, Event, Job, dedupe

ALL_BRANCHES = "ALL_BRANCHES"


@dataclass(frozen=True, slots=True)
class StepResult:
    """One job step, in the columns of expected-step-classification.csv."""

    job_key: str
    company_code: str
    product_class: str
    iso_week: str
    in_target_week: bool
    step_code: str
    classification: str
    touchless_actor: str | None
    human_events: int
    open_exception: bool
    correction_upgrade: bool
    case_ref: str = ""


@dataclass(frozen=True, slots=True)
class ScopeResult:
    """One scope of one week, in the columns of expected-rates.csv."""

    iso_week: str
    company_code: str
    scope: str
    jobs: int
    applicable_steps: int
    touchless: int
    manual: int
    unknown: int
    not_applicable: int
    touchless_by_agent: int
    touchless_by_system: int
    touchless_rate_pct: Decimal | None
    evidence_coverage_pct: Decimal | None
    correction_upgrades: int
    open_exceptions: int


@dataclass(frozen=True, slots=True)
class RegisterCheck:
    """Events that do not match the cohort register (red-team RT-14, RT-16)."""

    unregistered_jobs: tuple[str, ...]
    class_mismatches: tuple[str, ...]
    company_mismatches: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Class:
    classification: str
    actor: str | None
    human_events: int
    open_exception: bool


def _classify(events: Sequence[Event], *, apply_voids: bool = True) -> _Class:
    """Classify one job step (touchless-measure.md, section 2)."""
    voided: set[str] = set()
    if apply_voids:
        voided = {
            e.corrects_event_id
            for e in events
            if e.event_type == "step.corrected" and e.corrects_event_id
        }
    live = sorted(
        (e for e in events if e.event_type != "step.corrected" and e.event_id not in voided),
        key=lambda e: e.sort_key,
    )
    work = [e for e in live if e.event_type in WORK_TYPES]
    human = [e for e in work if e.actor_type == "human"]
    scope = [e for e in live if e.event_type == "step.applicable"]
    # A step a person has worked on never leaves the denominator (RT-12).
    if scope and scope[-1].applicable is False and not human:
        return _Class("not_applicable", None, 0, False)
    completions = [e for e in work if e.event_type == "step.completed"]
    exceptions = [e for e in work if e.event_type == "step.exception"]
    last_completion = completions[-1].sort_key if completions else None
    open_exception = any(
        last_completion is None or e.sort_key > last_completion for e in exceptions
    )
    if human:
        return _Class("manual", None, len(human), open_exception)
    # A blocking exception holds the step until a person acts or the exception is voided.
    # A bare system or agent completion does not release the hold (RT-18).
    if any(e.blocking for e in exceptions):
        return _Class("unknown", None, 0, True)
    if completions:
        return _Class("touchless", completions[-1].actor_type, 0, open_exception)
    return _Class("unknown", None, 0, open_exception)


def classify_steps(jobs: Sequence[Job], events: Sequence[Event], week: str) -> list[StepResult]:
    """Classify the eight steps of every job in the register (R6-AC1 to R6-AC5)."""
    by_step: dict[tuple[str, str], list[Event]] = defaultdict(list)
    for event in dedupe(events):
        by_step[(event.job_key, event.step_code)].append(event)
    rows: list[StepResult] = []
    for job in jobs:
        for step in STEPS:
            history = by_step.get((job.job_key, step), [])
            result = _classify(history)
            raw = _classify(history, apply_voids=False)
            # A correction never improves the measure (decision P-03): it may not make a step
            # touchless, and it may not take a manual or unknown step out of the denominator.
            # The step keeps its class before the correction and carries the flag.
            upgrade = (
                result.classification == "touchless" and raw.classification != "touchless"
            ) or (
                result.classification == "not_applicable"
                and raw.classification in ("manual", "unknown")
            )
            if upgrade:
                result = raw
            rows.append(
                StepResult(
                    job_key=job.job_key,
                    company_code=job.company_code,
                    product_class=job.product_class,
                    iso_week=job.iso_week,
                    in_target_week=job.iso_week == week,
                    step_code=step,
                    classification=result.classification,
                    touchless_actor=result.actor,
                    human_events=result.human_events,
                    open_exception=result.open_exception,
                    correction_upgrade=upgrade,
                )
            )
    return rows


def _pct(numerator: int, denominator: int) -> Decimal | None:
    if denominator == 0:
        return None
    value = Decimal(numerator) * 100 / Decimal(denominator)
    return value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def compute_scopes(steps: Sequence[StepResult], week: str) -> list[ScopeResult]:
    """Numbers per company code and reporting scope, plus ALL_BRANCHES (R6-AC6, R8-AC4)."""
    in_week = [s for s in steps if s.in_target_week and s.iso_week == week]
    companies = sorted({s.company_code for s in in_week}) + [ALL_BRANCHES]
    out: list[ScopeResult] = []
    for company in companies:
        for scope, classes in SCOPES.items():
            rows = [
                s
                for s in in_week
                if s.product_class in classes and company in (ALL_BRANCHES, s.company_code)
            ]
            if not rows:
                continue
            count = {k: 0 for k in ("touchless", "manual", "unknown", "not_applicable")}
            for row in rows:
                count[row.classification] += 1
            applicable = count["touchless"] + count["manual"] + count["unknown"]
            out.append(
                ScopeResult(
                    iso_week=week,
                    company_code=company,
                    scope=scope,
                    jobs=len({r.job_key for r in rows}),
                    applicable_steps=applicable,
                    touchless=count["touchless"],
                    manual=count["manual"],
                    unknown=count["unknown"],
                    not_applicable=count["not_applicable"],
                    touchless_by_agent=sum(
                        1
                        for r in rows
                        if r.classification == "touchless" and r.touchless_actor == "agent"
                    ),
                    touchless_by_system=sum(
                        1
                        for r in rows
                        if r.classification == "touchless" and r.touchless_actor == "system"
                    ),
                    touchless_rate_pct=_pct(count["touchless"], applicable),
                    evidence_coverage_pct=_pct(count["touchless"] + count["manual"], applicable),
                    correction_upgrades=sum(1 for r in rows if r.correction_upgrade),
                    open_exceptions=sum(1 for r in rows if r.open_exception),
                )
            )
    return out


def check_register(jobs: Sequence[Job], events: Sequence[Event]) -> RegisterCheck:
    """Report events whose job, class or company does not match the cohort register.

    The register, not the event file, is the denominator. Jobs left out of the event file
    stay in the measure as unknown steps (RT-16); relabeled classes are visible (RT-14).
    """
    register = {job.job_key: job for job in jobs}
    unregistered: set[str] = set()
    classes: set[str] = set()
    companies: set[str] = set()
    for event in events:
        job = register.get(event.job_key)
        if job is None:
            unregistered.add(event.job_key)
            continue
        if event.product_class != job.product_class:
            classes.add(event.job_key)
        if event.company_code != job.company_code:
            companies.add(event.job_key)
    return RegisterCheck(
        tuple(sorted(unregistered)), tuple(sorted(classes)), tuple(sorted(companies))
    )


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


def write_steps_csv(rows: Sequence[StepResult], path: Path) -> None:
    """Write step results in the columns of expected-step-classification.csv."""
    _write(path, [f.name for f in fields(StepResult)], rows)


def write_scopes_csv(rows: Sequence[ScopeResult], path: Path) -> None:
    """Write scope results in the columns of expected-rates.csv."""
    _write(path, [f.name for f in fields(ScopeResult)], rows)


def _write(
    path: Path, columns: list[str], rows: Sequence[StepResult] | Sequence[ScopeResult]
) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        for row in rows:
            writer.writerow([_cell(getattr(row, name)) for name in columns])
