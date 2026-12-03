"""Reference subscriber, completeness and replay against the golden MODEL events (R7)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from cw1kit.stream import (
    FileBridgeSource,
    Subscriber,
    completeness,
    http_app,
    ingest_request,
    replay,
)

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_FILE = ROOT / "contract" / "step-event.schema.json"
EVENTS_FILE = ROOT / "tests" / "golden" / "events.jsonl"


def _schema() -> dict[str, Any]:
    loaded = json.loads((SCHEMA_FILE).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _events() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in (EVENTS_FILE).read_text(encoding="utf-8").splitlines():
        if line.strip():
            loaded = json.loads(line)
            assert isinstance(loaded, dict)
            rows.append(loaded)
    return rows


def _occurred(event: dict[str, Any]) -> datetime:
    text = str(event["occurred_at"])
    return datetime.fromisoformat(text[:-1]).replace(tzinfo=UTC)


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _event_id(index: int) -> str:
    return f"11111111-1111-4111-8111-{index:012d}"


def _clone(base: dict[str, Any], index: int, occurred: datetime) -> dict[str, Any]:
    event = dict(base)
    event["event_id"] = _event_id(index)
    event["occurred_at"] = _stamp(occurred)
    return event


def test_golden_events_are_accepted_once() -> None:
    subscriber = Subscriber(_schema())
    events = _events()
    for event in events:
        result = subscriber.ingest(event, _occurred(event) + timedelta(seconds=1))
        assert result.status == "accepted"
        assert result.event_id == event["event_id"]
    stats = subscriber.stats()
    assert stats.received == 138
    assert stats.unique == 138
    assert stats.duplicates == 0
    assert stats.invalid == 0
    assert stats.integrity_errors == 0
    assert len(subscriber.accepted_ids()) == 138


def test_redelivery_changes_nothing() -> None:
    subscriber = Subscriber(_schema())
    events = _events()
    for event in events:
        subscriber.ingest(event, _occurred(event) + timedelta(seconds=1))
    watermark = subscriber.watermark
    accepted = subscriber.accepted_ids()
    for event in events:
        result = subscriber.ingest(json.dumps(event), _occurred(event) + timedelta(seconds=2))
        assert result.status == "duplicate"
    assert subscriber.accepted_ids() == accepted
    assert subscriber.watermark == watermark
    stats = subscriber.stats()
    assert stats.unique == 138
    assert stats.duplicates == 138
    assert stats.integrity_errors == 0


def test_reordering_does_not_change_the_accepted_set_or_the_watermark() -> None:
    events = _events()
    forward = Subscriber(_schema())
    backward = Subscriber(_schema())
    for event in events:
        forward.ingest(event, _occurred(event) + timedelta(seconds=1))
    for event in reversed(events):
        backward.ingest(event, _occurred(event) + timedelta(seconds=1))
    assert forward.accepted_ids() == backward.accepted_ids()
    assert forward.watermark == backward.watermark
    assert backward.stats().out_of_order > forward.stats().out_of_order


def test_a_lost_completion_lowers_the_measure_by_one_and_a_copy_does_not() -> None:
    completions = [event for event in _events() if event["event_type"] == "step.completed"]
    received = [
        {
            "event_id": event["event_id"],
            "occurred_at": event["occurred_at"],
            "received_at": _occurred(event) + timedelta(seconds=1),
        }
        for event in completions
    ]
    lag = timedelta(hours=1)
    full = completeness(completions, received, lag)
    assert full.expected == len(completions)
    assert full.matched == len(completions)
    assert full.absent == 0
    copied = completeness(completions, received + received, lag)
    assert copied.matched == full.matched
    assert copied.rate_percent == full.rate_percent
    lost = completeness(completions, received[:-1], lag)
    assert full.matched - lost.matched == 1
    assert lost.absent == 1
    reordered = completeness(completions, list(reversed(received)), lag)
    assert reordered.matched == full.matched


def test_completeness_rounds_half_up_and_reports_an_empty_scope_as_not_received() -> None:
    start = datetime(2026, 11, 30, tzinfo=UTC)
    completions = [{"event_id": _event_id(index), "occurred_at": start} for index in range(3)]
    received = [
        {"event_id": _event_id(index), "occurred_at": start, "received_at": start}
        for index in range(2)
    ]
    report = completeness(completions, received, timedelta(0))
    assert report.matched == 2
    assert report.absent == 1
    assert report.rate_percent is not None
    assert str(report.rate_percent) == "66.7"
    empty = completeness([], [], timedelta(seconds=30))
    assert empty.rate_percent is None
    assert "not received" in empty.summary


def test_a_late_event_is_outside_the_lag_and_a_conflict_does_not_match() -> None:
    start = datetime(2026, 11, 30, 8, tzinfo=UTC)
    completion = {"event_id": _event_id(1), "occurred_at": start}
    late = {
        "event_id": _event_id(1),
        "occurred_at": start,
        "received_at": start + timedelta(seconds=11),
    }
    report = completeness([completion], [late], timedelta(seconds=10))
    assert report.matched == 0
    assert report.outside_lag == 1
    conflict = completeness(
        [completion],
        [
            late,
            {
                "event_id": _event_id(1),
                "occurred_at": start + timedelta(seconds=1),
                "received_at": start,
            },
        ],
        timedelta(seconds=10),
    )
    assert conflict.matched == 0
    assert conflict.conflicts == 1


def test_same_id_with_different_content_is_an_integrity_error_and_the_first_body_stands() -> None:
    subscriber = Subscriber(_schema())
    event = _events()[0]
    received = _occurred(event) + timedelta(seconds=1)
    assert subscriber.ingest(event, received).status == "accepted"
    clash = dict(event)
    clash["actor_id"] = "agent:other-model"
    result = subscriber.ingest(clash, received)
    assert result.status == "integrity_error"
    assert subscriber.stats().unique == 1
    assert subscriber.stats().integrity_errors == 1
    assert subscriber.ingest(event, received).status == "duplicate"
    assert subscriber.accepted_ids() == {event["event_id"]}


def test_an_event_that_breaks_the_schema_is_invalid_and_does_not_move_the_watermark() -> None:
    subscriber = Subscriber(_schema())
    event = dict(_events()[0])
    del event["job_key"]
    result = subscriber.ingest(event, datetime(2026, 11, 30, tzinfo=UTC))
    assert result.status == "invalid"
    assert result.errors
    stats = subscriber.stats()
    assert stats.invalid == 1
    assert stats.unique == 0
    assert subscriber.watermark is None
    assert stats.latency_p50_ms is None


def test_latency_percentiles_use_the_linear_rank() -> None:
    subscriber = Subscriber(_schema())
    base = _events()[0]
    origin = datetime(2026, 11, 30, 7, tzinfo=UTC)
    for index, latency_ms in enumerate((10, 20, 30, 40, 50), start=1):
        occurred = origin + timedelta(minutes=index)
        event = _clone(base, index, occurred)
        subscriber.ingest(event, occurred + timedelta(milliseconds=latency_ms))
    stats = subscriber.stats()
    assert stats.latency_p50_ms == 30
    assert stats.latency_max_ms == 50
    assert stats.latency_p95_ms == pytest.approx(48)
    assert stats.latency_p99_ms == pytest.approx(49.6)
    assert subscriber.watermark == origin + timedelta(minutes=5)
    assert stats.out_of_order == 0


def test_an_earlier_event_is_out_of_order_and_a_naive_clock_is_refused() -> None:
    subscriber = Subscriber(_schema())
    base = _events()[0]
    later = datetime(2026, 11, 30, 12, tzinfo=UTC)
    earlier = datetime(2026, 11, 30, 9, tzinfo=UTC)
    subscriber.ingest(_clone(base, 1, later), later)
    result = subscriber.ingest(_clone(base, 2, earlier), later)
    assert result.status == "accepted"
    assert subscriber.stats().out_of_order == 1
    assert subscriber.watermark == later
    with pytest.raises(ValueError, match="timezone-aware"):
        subscriber.ingest(_clone(base, 3, earlier), datetime(2026, 11, 30, 12))


def test_resume_from_a_watermark_counts_an_older_event_as_out_of_order() -> None:
    subscriber = Subscriber(_schema())
    watermark = datetime(2026, 11, 30, 12, tzinfo=UTC)
    subscriber.resume_from(watermark)
    assert subscriber.watermark == watermark
    base = _events()[0]
    subscriber.ingest(_clone(base, 1, watermark - timedelta(hours=1)), watermark)
    assert subscriber.stats().out_of_order == 1
    with pytest.raises(ValueError, match="cannot resume"):
        subscriber.resume_from(watermark)


def test_file_bridge_reads_each_line_once_and_resumes_at_the_watermark(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "drop"
    folder.mkdir()
    state = tmp_path / "state.json"
    events = _events()[:3]
    path = folder / "batch.jsonl"
    path.write_text(json.dumps(events[0]), encoding="utf-8")
    received = datetime(2026, 12, 1, tzinfo=UTC)
    source = FileBridgeSource(folder, Subscriber(_schema()), state_path=state)
    assert source.poll(received) == ()
    path.write_text(json.dumps(events[0]) + "\n" + json.dumps(events[1]) + "\n", encoding="utf-8")
    first = source.poll(received)
    assert [item.status for item in first] == ["accepted", "accepted"]
    assert source.poll(received) == ()
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(events[2]) + "\n")
    second = source.poll(received)
    assert [item.status for item in second] == ["accepted"]
    watermark = source.watermark
    restarted = FileBridgeSource(folder, Subscriber(_schema()), state_path=state)
    assert restarted.poll(received) == ()
    assert restarted.watermark == watermark
    assert restarted._subscriber.stats().unique == 0


def test_replay_is_deterministic_and_does_not_wait(tmp_path: Path) -> None:
    del tmp_path
    events = _events()[:8]
    kwargs: dict[str, Any] = {
        "rate_per_s": 10,
        "jitter_ms": 25,
        "duplicate_rate": 0.5,
        "reorder_window": 3,
        "seed": 7,
    }
    first = replay(events, **kwargs)
    second = replay(events, **kwargs)
    assert [(item.received_at, item.duplicate, item.raw["event_id"]) for item in first] == [
        (item.received_at, item.duplicate, item.raw["event_id"]) for item in second
    ]
    ordered = replay(
        events,
        rate_per_s=5,
        jitter_ms=0,
        duplicate_rate=0,
        reorder_window=0,
        seed=1,
    )
    assert [item.raw["event_id"] for item in ordered] == [event["event_id"] for event in events]
    assert all(item.duplicate is False for item in ordered)
    assert ordered[1].received_at - ordered[0].received_at == timedelta(milliseconds=200)
    duplicated = replay(
        events,
        rate_per_s=5,
        jitter_ms=0,
        duplicate_rate=1,
        reorder_window=0,
        seed=1,
    )
    assert sum(item.duplicate for item in duplicated) == len(events)
    subscriber = Subscriber(_schema())
    for delivery in duplicated:
        subscriber.ingest(delivery.raw, delivery.received_at)
    assert subscriber.stats().unique == len(events)
    assert subscriber.stats().duplicates == len(events)
    assert replay([], rate_per_s=1, jitter_ms=0, duplicate_rate=0, reorder_window=0, seed=1) == ()
    with pytest.raises(ValueError):
        replay(events, rate_per_s=0, jitter_ms=0, duplicate_rate=0, reorder_window=0, seed=1)


def test_ingest_request_and_optional_http_receiver() -> None:
    subscriber = Subscriber(_schema())
    event = _events()[0]
    body = json.dumps(event).encode("utf-8")
    code, payload = ingest_request(subscriber, body, "2026-11-30T08:00:00Z")
    assert code == 202
    assert payload["status"] == "accepted"
    code, payload = ingest_request(subscriber, body, "2026-11-30T08:00:01Z")
    assert code == 200
    assert payload["status"] == "duplicate"
    code, payload = ingest_request(subscriber, body, None)
    assert code == 400
    assert "absent" in payload["errors"][0]
    pytest.importorskip("starlette")
    from starlette.testclient import TestClient

    app = http_app(Subscriber(_schema()))
    client = TestClient(app)
    response = client.post(
        "/events",
        content=body,
        headers={"X-Received-At": "2026-11-30T08:00:00Z"},
    )
    assert response.status_code == 202
    assert response.json()["event_id"] == event["event_id"]
    missing = client.post("/events", content=body)
    assert missing.status_code == 400
    assert "absent" in missing.json()["errors"][0]
