"""Stale handovers: which version of the order governs the later steps."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from cw1kit.cli import main
from cw1kit.handover import stale_handovers
from cw1kit.model import Event

START = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)


def ev(
    n: int, step: str, minutes: int, event_type: str = "step.completed", job: str = "J1"
) -> Event:
    return Event(
        event_id=f"00000000-0000-4000-8000-{n:012d}",
        schema_version="0.1.0",
        event_type=event_type,
        job_key=job,
        company_code="MODEL-KF",
        product_class="general_cargo",
        step_code=step,
        actor_type="system",
        actor_id="svc:model",
        occurred_at=START + timedelta(minutes=minutes),
    )


def test_no_change_no_finding() -> None:
    events = [ev(1, "order_intake", 0), ev(2, "carrier_booking", 10), ev(3, "invoice", 20)]
    assert stale_handovers(events) == []


def test_order_change_after_booking_is_stale_until_rebooked() -> None:
    events = [ev(1, "order_intake", 0), ev(2, "carrier_booking", 10), ev(3, "order_intake", 30)]
    stale = stale_handovers(events)
    assert [(s.upstream_step, s.downstream_step) for s in stale] == [
        ("order_intake", "carrier_booking")
    ]
    assert stale_handovers([*events, ev(4, "carrier_booking", 40)]) == []


def test_override_counts_as_a_change_and_rate_governs_the_invoice() -> None:
    events = [ev(1, "rate", 0), ev(2, "invoice", 10), ev(3, "rate", 20, "step.override")]
    assert [s.downstream_step for s in stale_handovers(events)] == ["invoice"]


def test_steps_not_yet_done_are_not_stale() -> None:
    events = [ev(1, "order_intake", 0), ev(2, "order_intake", 5), ev(3, "documents", 10)]
    assert stale_handovers(events) == []


def test_only_the_latest_change_counts_and_jobs_stay_apart() -> None:
    events = [
        ev(1, "order_intake", 0),
        ev(2, "documents", 10),
        ev(3, "order_intake", 20),
        ev(4, "documents", 30),
        ev(5, "order_intake", 40),
        ev(6, "order_intake", 0, job="J2"),
        ev(7, "documents", 10, job="J2"),
    ]
    stale = stale_handovers(events)
    assert [(s.job_key, s.change_event_id[-2:]) for s in stale] == [("J1", "05")]


def test_exceptions_and_evidence_do_not_change_the_version() -> None:
    events = [
        ev(1, "order_intake", 0),
        ev(2, "carrier_booking", 10),
        ev(3, "order_intake", 20, "step.exception"),
        ev(4, "order_intake", 25, "step.evidence"),
    ]
    assert stale_handovers(events) == []


def test_cli_on_the_valid_example_export() -> None:
    export = Path(__file__).parents[1] / "examples/exports/valid-export.jsonl"
    assert main(["handover", str(export)]) == 0
