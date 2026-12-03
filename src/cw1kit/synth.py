"""Seeded generator of valid, synthetic event histories (MODEL data only).

Used by the property tests and for load or latency rehearsals. Every event it writes is
valid under step-event.schema.json 0.1.0. Nothing here resembles real operations.
"""

from __future__ import annotations

import random
import uuid
from datetime import UTC, date, datetime, timedelta

from cw1kit.model import SCHEMA_VERSION, STEPS, Event, Job

_NS = uuid.UUID("0b1f6a52-3c4d-4e8f-9a10-6d2e7c5b8f31")
_REASONS: dict[str, str] = {
    "MODEL-01": "rule_not_met",
    "MODEL-02": "data_unavailable",
    "MODEL-03": "source_unreadable",
    "MODEL-04": "external_party",
    "MODEL-06": "compliance_hold",
    "MODEL-07": "commercial_override",
    "MODEL-09": "data_conflict",
}
_ACTOR = {"human": "role:operator", "agent": "agent:intake-reader", "system": "svc:workflow"}
SCENARIOS: tuple[tuple[str, int], ...] = (
    ("system", 30),
    ("agent", 14),
    ("human", 10),
    ("override", 5),
    ("exception_then_agent", 5),
    ("exception_then_human", 5),
    ("blocking_hold", 3),
    ("absent", 4),
    ("not_applicable", 6),
    ("void_system_then_human", 3),
    ("void_human_then_system", 3),
    ("human_evidence", 4),
    ("agent_then_system", 4),
    ("repeated_human", 4),
)


def week_monday(week: str) -> date:
    """Monday of an ISO week label such as 2026-W49."""
    year, number = week.split("-W")
    return date.fromisocalendar(int(year), int(number), 1)


class _Builder:
    def __init__(self, seed: int, job: Job, step: str, start: datetime) -> None:
        self.seed, self.job, self.step, self.t, self.n = seed, job, step, start, 0
        self.events: list[Event] = []

    def add(self, event_type: str, actor: str, **extra: object) -> Event:
        self.n += 1
        self.t += timedelta(minutes=3)
        reason = extra.pop("reason", None)
        values: dict[str, object] = {
            "event_id": str(
                uuid.uuid5(_NS, f"{self.seed}/{self.job.job_key}/{self.step}/{self.n}")
            ),
            "schema_version": SCHEMA_VERSION,
            "event_type": event_type,
            "job_key": self.job.job_key,
            "company_code": self.job.company_code,
            "product_class": self.job.product_class,
            "step_code": self.step,
            "actor_type": actor,
            "actor_id": _ACTOR[actor],
            "occurred_at": self.t,
        }
        if isinstance(reason, str):
            values.update(
                reason_code=reason, reason_set_version="MODEL-RS-1", reason_family=_REASONS[reason]
            )
        values.update(extra)
        event = Event(**values)  # type: ignore[arg-type]
        self.events.append(event)
        return event


def _scenario(b: _Builder, name: str, rng: random.Random) -> None:
    reason = rng.choice(sorted(_REASONS))
    if name in ("system", "agent"):
        b.add("step.completed", name)
    elif name == "human":
        b.add("step.completed", "human", reason=reason)
    elif name == "override":
        first = b.add("step.completed", "agent")
        b.add("step.override", "human", reason=reason, overrides_event_id=first.event_id)
    elif name == "exception_then_agent":
        b.add("step.exception", "system", reason="MODEL-04", blocking=False)
        b.add("step.completed", "agent")
    elif name == "exception_then_human":
        b.add("step.exception", "system", reason="MODEL-02", blocking=False)
        b.add("step.completed", "human", reason="MODEL-02")
    elif name == "blocking_hold":
        b.add("step.exception", "system", reason="MODEL-06", blocking=True)
    elif name == "not_applicable":
        b.add("step.applicable", "system", applicable=False, rule_version="MODEL-SCOPE-1")
    elif name == "void_system_then_human":
        wrong = b.add("step.completed", "system")
        b.add("step.corrected", "system", reason="MODEL-09", corrects_event_id=wrong.event_id)
        b.add("step.completed", "human", reason="MODEL-09")
    elif name == "void_human_then_system":
        wrong = b.add("step.completed", "human", reason="MODEL-01")
        b.add("step.corrected", "human", reason="MODEL-01", corrects_event_id=wrong.event_id)
        b.add("step.completed", "system")
    elif name == "human_evidence":
        b.add("step.completed", "system")
        b.add("step.evidence", "human", evidence_reference="cw1-ref:MODEL/upload")
    elif name == "agent_then_system":
        b.add("step.completed", "agent")
        b.add("step.completed", "system")
    elif name == "repeated_human":
        for _ in range(rng.randint(2, 4)):
            b.add("step.evidence", "human", evidence_reference="cw1-ref:MODEL/doc")
        b.add("step.completed", "human", reason=reason)
    # "absent" writes nothing


def histories(
    seed: int, n_jobs: int, *, week: str = "2026-W49", companies: int = 2
) -> tuple[list[Job], list[Event]]:
    """Return a cohort register and a valid event history for it, reproducible by seed."""
    rng = random.Random(seed)
    monday = week_monday(week)
    names = [name for name, _ in SCENARIOS]
    weights = [weight for _, weight in SCENARIOS]
    jobs: list[Job] = []
    events: list[Event] = []
    for n in range(1, n_jobs + 1):
        product = rng.choices(["general_cargo", "other", "project"], [70, 15, 15])[0]
        cohort = monday + timedelta(days=rng.randrange(7))
        job = Job(
            f"J-SYN-{seed}-{n:04d}", f"MODEL-{chr(65 + rng.randrange(companies))}", product, cohort
        )
        jobs.append(job)
        start = datetime(cohort.year, cohort.month, cohort.day, 6, 0, tzinfo=UTC)
        for i, step in enumerate(STEPS):
            builder = _Builder(seed, job, step, start + timedelta(hours=i))
            _scenario(builder, rng.choices(names, weights)[0], rng)
            events.extend(builder.events)
    rng.shuffle(events)
    return jobs, events
