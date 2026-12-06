"""Handovers between steps: stale ones and open ones.

Stale: a downstream step still rests on a superseded version of an upstream step.
Open: the order was taken (sales is done) but no later step has started (operations is not).

When the order or the rate changes after the booking, the documents, the customs data or the
invoice were completed, someone has to decide which version governs and redo the later step.
This check names every job where an upstream step changed after a downstream step was done and
the downstream step was not done again. It reads step events only; nothing here knows the
internals of any freight system.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from cw1kit.model import Event, dedupe

# Which later steps are built on which earlier step.
DEPENDS: Mapping[str, tuple[str, ...]] = {
    "order_intake": ("carrier_booking", "documents", "customs_data", "invoice"),
    "rate": ("invoice",),
}
# Events that set a step's governing version.
CHANGING = frozenset({"step.completed", "step.override"})


@dataclass(frozen=True, slots=True)
class StaleHandover:
    job_key: str
    upstream_step: str
    change_event_id: str
    changed_at: datetime
    downstream_step: str
    last_done_at: datetime


def stale_handovers(events: Iterable[Event]) -> list[StaleHandover]:
    """Every (job, upstream, downstream) pair whose downstream step predates the last change.

    The first completion of an upstream step sets its version; every later completion or
    override is a change. A downstream step done before the latest change and never after
    it is stale.
    """
    by_job: dict[str, list[Event]] = defaultdict(list)
    for event in dedupe(events):
        if event.event_type in CHANGING:
            by_job[event.job_key].append(event)
    found: list[StaleHandover] = []
    for job_key, history in by_job.items():
        history.sort(key=lambda e: e.sort_key)
        for upstream, downstream_steps in DEPENDS.items():
            changes = [e for e in history if e.step_code == upstream][1:]
            if not changes:
                continue
            latest = changes[-1]
            for downstream in downstream_steps:
                done = [e for e in history if e.step_code == downstream]
                before = [e for e in done if e.sort_key < latest.sort_key]
                after = [e for e in done if e.sort_key > latest.sort_key]
                if before and not after:
                    found.append(
                        StaleHandover(
                            job_key=job_key,
                            upstream_step=upstream,
                            change_event_id=latest.event_id,
                            changed_at=latest.occurred_at,
                            downstream_step=downstream,
                            last_done_at=before[-1].occurred_at,
                        )
                    )
    return sorted(found, key=lambda s: (s.job_key, s.upstream_step, s.downstream_step))


@dataclass(frozen=True, slots=True)
class OpenHandover:
    job_key: str
    order_completed_at: datetime
    hours_waiting: float


def open_handovers(
    events: Iterable[Event], as_of: datetime | None = None, max_hours: float = 24.0
) -> list[OpenHandover]:
    """Jobs whose order intake is complete while no downstream step has any event yet.

    `as_of` defaults to the latest event in the input, so a file gives the same answer
    whenever it is checked. A job counts only after `max_hours` without a downstream event.
    """
    events = dedupe(events)
    if not events:
        return []
    now = as_of or max(e.occurred_at for e in events)
    downstream = set(DEPENDS["order_intake"])
    by_job: dict[str, list[Event]] = defaultdict(list)
    for event in events:
        by_job[event.job_key].append(event)
    found = []
    for job_key, history in sorted(by_job.items()):
        intake = [
            e for e in history if e.step_code == "order_intake" and e.event_type == "step.completed"
        ]
        if not intake or any(e.step_code in downstream for e in history):
            continue
        first = min(e.occurred_at for e in intake)
        waiting = now - first
        if waiting > timedelta(hours=max_hours):
            found.append(OpenHandover(job_key, first, round(waiting.total_seconds() / 3600, 1)))
    return found
