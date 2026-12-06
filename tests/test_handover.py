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


def test_open_handover_after_the_limit_only() -> None:
    from cw1kit.handover import open_handovers

    events = [ev(1, "order_intake", 0), ev(2, "rate", 5)]
    assert open_handovers(events, START + timedelta(hours=23)) == []
    (gap,) = open_handovers(events, START + timedelta(hours=25))
    assert gap.job_key == "J1" and gap.hours_waiting == 25.0


def test_any_downstream_event_closes_the_gap() -> None:
    from cw1kit.handover import open_handovers

    events = [ev(1, "order_intake", 0), ev(2, "carrier_booking", 30, "step.started")]
    assert open_handovers(events, START + timedelta(hours=48)) == []


def test_no_order_no_gap() -> None:
    from cw1kit.handover import open_handovers

    assert open_handovers([ev(1, "rate", 0)], START + timedelta(hours=48)) == []
    assert open_handovers([]) == []


def test_handover_gap_export_validates_and_shows_one_gap(capsys) -> None:  # type: ignore[no-untyped-def]
    export = Path(__file__).parents[1] / "examples/exports/handover-gap-export.jsonl"
    assert main(["check-export", str(export)]) == 0
    capsys.readouterr()
    assert main(["handover", str(export)]) == 1
    out = capsys.readouterr().out
    assert "J-MODEL-0103: order taken 2026-12-02 15:40Z" in out
    assert "J-MODEL-0104" not in out
    assert "0 stale handovers, 1 open handovers" in out
