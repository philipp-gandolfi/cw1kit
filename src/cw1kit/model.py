"""Data model of the step-event contract 0.1.0 (contract/step-event.schema.json).

Plain, typed carriers for events and jobs, plus loaders for the Annex D file formats.
The kit tests from the outside: nothing here knows CargoWise internals.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "0.1.0"
STEPS: tuple[str, ...] = (
    "order_intake",
    "rate",
    "carrier_booking",
    "documents",
    "status",
    "customs_data",
    "invoice",
    "cost_match",
)
PRODUCT_CLASSES: tuple[str, ...] = ("general_cargo", "other", "project")
SCOPES: Mapping[str, frozenset[str]] = {
    "all_standard": frozenset({"general_cargo", "other"}),
    "general_cargo": frozenset({"general_cargo"}),
    "other": frozenset({"other"}),
    "project": frozenset({"project"}),
}
WORK_TYPES: frozenset[str] = frozenset(
    {"step.completed", "step.override", "step.exception", "step.evidence"}
)


class IntegrityError(ValueError):
    """The same event_id arrived with different content (R7-AC4, red-team RT-02)."""


def parse_utc(text: str) -> datetime:
    """Parse an occurred_at value. Only UTC with a trailing Z is accepted (schema 0.1.0)."""
    if not text.endswith("Z"):
        raise ValueError(f"occurred_at must be UTC with a trailing Z: {text!r}")
    value = datetime.fromisoformat(text[:-1] + "+00:00")
    return value.astimezone(UTC)


def format_utc(value: datetime) -> str:
    """Format a datetime as the contract writes it."""
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def iso_week(day: date) -> str:
    """ISO week label such as 2026-W49 (Monday to Sunday)."""
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


@dataclass(frozen=True, slots=True)
class Event:
    """One fact about one step of one job (step-event.schema.json 0.1.0)."""

    event_id: str
    schema_version: str
    event_type: str
    job_key: str
    company_code: str
    product_class: str
    step_code: str
    actor_type: str
    actor_id: str
    occurred_at: datetime
    source_lane: str | None = None
    correlation_id: str | None = None
    reason_code: str | None = None
    reason_set_version: str | None = None
    reason_family: str | None = None
    evidence_reference: str | None = None
    applicable: bool | None = None
    rule_version: str | None = None
    overrides_event_id: str | None = None
    blocking: bool | None = None
    corrects_event_id: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Event:
        """Build an event from a decoded JSON object. Unknown properties are refused."""
        names = {item.name for item in fields(cls)}
        unknown = set(data) - names
        if unknown:
            raise ValueError(f"unknown properties: {sorted(unknown)}")
        values = dict(data)
        values["occurred_at"] = parse_utc(str(data["occurred_at"]))
        return cls(**values)

    def to_dict(self) -> dict[str, Any]:
        """Return the event as the contract writes it; absent optional fields are left out."""
        out: dict[str, Any] = {}
        for item in fields(self):
            value = getattr(self, item.name)
            if value is None:
                continue
            out[item.name] = format_utc(value) if item.name == "occurred_at" else value
        return out

    @property
    def sort_key(self) -> tuple[datetime, str]:
        """Order of facts: occurred_at, then event_id. Receipt order is never an input (RT-03)."""
        return (self.occurred_at, self.event_id)


@dataclass(frozen=True, slots=True)
class Job:
    """One job of the cohort register (tests/golden/jobs.csv)."""

    job_key: str
    company_code: str
    product_class: str
    cohort_date: date

    @property
    def iso_week(self) -> str:
        """The ISO week the job belongs to. Event times never move a job (A-04)."""
        return iso_week(self.cohort_date)


def load_events(path: Path) -> list[Event]:
    """Load a JSONL file of events. Blank lines are skipped."""
    events: list[Event] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                events.append(Event.from_dict(json.loads(line)))
    return events


def load_jobs(path: Path) -> list[Job]:
    """Load the cohort register in the format of tests/golden/jobs.csv."""
    with path.open(encoding="utf-8", newline="") as handle:
        return [
            Job(
                job_key=row["job_key"],
                company_code=row["company_code"],
                product_class=row["product_class"],
                cohort_date=date.fromisoformat(row["cohort_date"]),
            )
            for row in csv.DictReader(handle)
        ]


def dedupe(events: Iterable[Event]) -> list[Event]:
    """Collapse redelivered events by event_id (R7-AC4).

    An identical redelivery is dropped. The same event_id with different content raises
    IntegrityError: a second body must never replace the first (RT-02).
    """
    seen: dict[str, Event] = {}
    for event in events:
        first = seen.get(event.event_id)
        if first is None:
            seen[event.event_id] = event
        elif first != event:
            raise IntegrityError(f"event_id {event.event_id} arrived with different content")
    return list(seen.values())
