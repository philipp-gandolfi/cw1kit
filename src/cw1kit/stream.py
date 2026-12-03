"""Reference subscriber for step events (R7).

The subscriber checks the contract from the outside. It validates, deduplicates,
records a watermark and reports completeness M-R7-01. It does not build a
shipment and it does not call CargoWise.
"""

from __future__ import annotations

import importlib
import json
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal, cast

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

IngestStatus = Literal["accepted", "duplicate", "invalid", "integrity_error"]


@dataclass(frozen=True, slots=True)
class IngestResult:
    """What one delivery did to the subscriber (R7-AC4)."""

    status: IngestStatus
    event_id: str | None
    errors: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StreamStats:
    """Counters and latency for one subscriber.

    Latency is ``received_at - occurred_at`` in milliseconds, over first-time
    accepted events only. Percentiles use the linear method between the nearest
    ranks (Hyndman-Fan type 7).
    """

    received: int
    unique: int
    duplicates: int
    invalid: int
    out_of_order: int
    integrity_errors: int
    latency_p50_ms: float | None
    latency_p95_ms: float | None
    latency_p99_ms: float | None
    latency_max_ms: float | None


@dataclass(frozen=True, slots=True)
class CompletenessReport:
    """M-R7-01 for one scope: exactly one matching event inside the lag."""

    expected: int
    matched: int
    absent: int
    outside_lag: int
    conflicts: int
    rate_percent: Decimal | None
    summary: str


@dataclass(frozen=True, slots=True)
class Delivery:
    """One simulated delivery. ``duplicate`` is true when the payload was sent again."""

    raw: dict[str, Any]
    received_at: datetime
    duplicate: bool


class Subscriber:
    """Validate, deduplicate and measure a stream of step events (R7).

    The same ``event_id`` with the same content is a duplicate and changes
    nothing. The same ``event_id`` with different content is an integrity error
    and is not applied (R7-AC4).
    """

    def __init__(self, schema: Mapping[str, Any]) -> None:
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            raise ValueError("The step-event schema itself is not valid.") from exc
        self._validator = Draft202012Validator(schema)
        self._bodies: dict[str, str] = {}
        self._latencies_ms: list[float] = []
        self._watermark: datetime | None = None
        self._received = 0
        self._unique = 0
        self._duplicates = 0
        self._invalid = 0
        self._out_of_order = 0
        self._integrity_errors = 0

    @property
    def watermark(self) -> datetime | None:
        """Latest ``occurred_at`` among accepted events, or None when nothing was accepted."""
        return self._watermark

    def accepted_ids(self) -> frozenset[str]:
        """Event ids accepted so far. Delivery order is not part of the set (R7)."""
        return frozenset(self._bodies)

    def resume_from(self, watermark: datetime) -> None:
        """Continue out-of-order detection from a stored watermark (R7).

        Does not invent events. Refuses to move a subscriber that has already
        accepted an event.
        """
        if self._bodies:
            raise ValueError("A subscriber that has accepted events cannot resume over them.")
        if watermark.tzinfo is None:
            raise ValueError("watermark must be timezone-aware")
        self._watermark = watermark.astimezone(UTC)

    def ingest(self, raw: Mapping[str, Any] | str | bytes, received_at: datetime) -> IngestResult:
        """Validate one delivery and update the watermark and the counters (R7)."""
        self._received += 1
        if received_at.tzinfo is None:
            raise ValueError("received_at must be timezone-aware")
        received = received_at.astimezone(UTC)
        payload = _parse_raw(raw)
        if payload is None:
            self._invalid += 1
            return IngestResult("invalid", None, ("The body is not a JSON object.",))
        errors = tuple(sorted(err.message for err in self._validator.iter_errors(payload)))
        event_id = payload.get("event_id")
        stored_id = event_id if isinstance(event_id, str) else None
        if errors:
            self._invalid += 1
            return IngestResult("invalid", stored_id, errors)
        assert stored_id is not None
        body = _canonical(payload)
        previous = self._bodies.get(stored_id)
        if previous is not None:
            if previous != body:
                self._integrity_errors += 1
                return IngestResult(
                    "integrity_error",
                    stored_id,
                    ("The same event_id arrived with different content.",),
                )
            self._duplicates += 1
            return IngestResult("duplicate", stored_id, ())
        occurred = _parse_utc(cast(str, payload["occurred_at"]))
        if self._watermark is not None and occurred < self._watermark:
            self._out_of_order += 1
        if self._watermark is None or occurred > self._watermark:
            self._watermark = occurred
        self._latencies_ms.append((received - occurred).total_seconds() * 1000.0)
        self._bodies[stored_id] = body
        self._unique += 1
        return IngestResult("accepted", stored_id, ())

    def stats(self) -> StreamStats:
        """A snapshot of the counters. Later deliveries do not change the returned value."""
        samples = self._latencies_ms
        return StreamStats(
            received=self._received,
            unique=self._unique,
            duplicates=self._duplicates,
            invalid=self._invalid,
            out_of_order=self._out_of_order,
            integrity_errors=self._integrity_errors,
            latency_p50_ms=_percentile(samples, 50),
            latency_p95_ms=_percentile(samples, 95),
            latency_p99_ms=_percentile(samples, 99),
            latency_max_ms=max(samples) if samples else None,
        )


def completeness(
    completions: Sequence[Mapping[str, Any]],
    received: Sequence[Mapping[str, Any]],
    lag: timedelta,
) -> CompletenessReport:
    """Score M-R7-01.

    A completion is matched when, after identical ``event_id`` receipts collapse
    to the earliest ``received_at``, exactly one receipt remains, its
    ``occurred_at`` equals the completion, and ``0 <= received_at - occurred_at
    <= lag``. A lost event lowers the matched count by one. A second identical
    delivery does not. Receipts of the same id with a different ``occurred_at``
    are a conflict and do not match.
    """
    if lag < timedelta(0):
        raise ValueError("lag must not be negative")
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for item in received:
        event_id = item.get("event_id")
        if not isinstance(event_id, str):
            raise ValueError("every received event needs an event_id")
        grouped.setdefault(event_id, []).append(item)
    matched = 0
    absent = 0
    outside = 0
    conflicts = 0
    for completion in completions:
        event_id = completion.get("event_id")
        if not isinstance(event_id, str):
            raise ValueError("every completion needs an event_id")
        expected_at = _as_utc(completion.get("occurred_at"), "occurred_at")
        receipts = grouped.get(event_id, [])
        if not receipts:
            absent += 1
            continue
        occurred_values = {_as_utc(item.get("occurred_at"), "occurred_at") for item in receipts}
        if occurred_values != {expected_at}:
            conflicts += 1
            continue
        earliest = min(_as_utc(item.get("received_at"), "received_at") for item in receipts)
        delta = earliest - expected_at
        if timedelta(0) <= delta <= lag:
            matched += 1
        else:
            outside += 1
    expected = len(completions)
    if expected == 0:
        rate = None
        summary = "No completions were in scope, so the completeness rate is not received."
    else:
        rate = (Decimal(matched) / Decimal(expected) * Decimal(100)).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        summary = (
            f"{matched} of {expected} completions had exactly one event inside the lag "
            f"({rate} percent)."
        )
    return CompletenessReport(
        expected=expected,
        matched=matched,
        absent=absent,
        outside_lag=outside,
        conflicts=conflicts,
        rate_percent=rate,
        summary=summary,
    )


class FileBridgeSource:
    """Read JSONL files from a drop folder once and resume from the stored offset (R7).

    A line is consumed only when it ends in a newline, so a writer can append.
    The watermark is stored beside the offsets. A later source with the same
    state file does not read those lines again.
    """

    def __init__(self, folder: Path, subscriber: Subscriber, *, state_path: Path) -> None:
        self._folder = folder
        self._subscriber = subscriber
        self._state_path = state_path
        self._offsets: dict[str, int] = {}
        self._persisted_watermark: datetime | None = None
        self._load()

    @property
    def watermark(self) -> datetime | None:
        """The subscriber watermark, or the stored one when this process has not accepted yet."""
        if self._subscriber.watermark is not None:
            return self._subscriber.watermark
        return self._persisted_watermark

    def poll(self, received_at: datetime) -> tuple[IngestResult, ...]:
        """Ingest complete lines that this state file has not consumed yet (R7)."""
        if received_at.tzinfo is None:
            raise ValueError("received_at must be timezone-aware")
        results: list[IngestResult] = []
        for path in sorted(self._folder.glob("*.jsonl")):
            offset = self._offsets.get(path.name, 0)
            lines, new_offset = _read_complete_lines(path, offset)
            if new_offset == offset:
                continue
            for line in lines:
                results.append(self._subscriber.ingest(line, received_at))
            self._offsets[path.name] = new_offset
        self._persisted_watermark = self._subscriber.watermark
        self._save()
        return tuple(results)

    def _load(self) -> None:
        if not self._state_path.exists():
            return
        raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        files = raw.get("files", {})
        if isinstance(files, dict):
            self._offsets = {str(name): int(offset) for name, offset in files.items()}
        watermark = raw.get("watermark")
        if isinstance(watermark, str):
            self._persisted_watermark = _parse_utc(watermark)
            if self._subscriber.watermark is None and not self._subscriber.accepted_ids():
                self._subscriber.resume_from(self._persisted_watermark)

    def _save(self) -> None:
        watermark = self._subscriber.watermark or self._persisted_watermark
        payload = {
            "files": self._offsets,
            "watermark": _format_utc(watermark) if watermark is not None else None,
        }
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        temporary.replace(self._state_path)


def replay(
    events: Sequence[Mapping[str, Any]],
    *,
    rate_per_s: float,
    jitter_ms: float,
    duplicate_rate: float,
    reorder_window: int,
    seed: int,
    start: datetime | None = None,
) -> tuple[Delivery, ...]:
    """Build a delivery stream on a simulated clock (R7).

    Nothing waits on wall time. ``seed`` fixes the jitter, the reorder and the
    duplicates. A duplicate carries the same payload and is marked ``duplicate``.
    """
    if rate_per_s <= 0:
        raise ValueError("rate_per_s must be positive")
    if jitter_ms < 0 or not 0 <= duplicate_rate <= 1 or reorder_window < 0:
        raise ValueError("jitter_ms, duplicate_rate or reorder_window is out of range")
    if not events:
        return ()
    origin = start or datetime(2026, 1, 1, tzinfo=UTC)
    if origin.tzinfo is None:
        raise ValueError("start must be timezone-aware")
    origin = origin.astimezone(UTC)
    rng = random.Random(seed)
    step = 1.0 / rate_per_s
    scheduled: list[tuple[datetime, dict[str, Any]]] = []
    for index, event in enumerate(events):
        jitter = rng.uniform(-jitter_ms, jitter_ms) / 1000.0 if jitter_ms else 0.0
        when = origin + timedelta(seconds=index * step + jitter)
        scheduled.append((when, dict(event)))
    if reorder_window > 0:
        keys = [index + rng.random() * reorder_window for index in range(len(scheduled))]
        order = sorted(range(len(scheduled)), key=lambda position: (keys[position], position))
        scheduled = [scheduled[position] for position in order]
    deliveries = [
        Delivery(raw=payload, received_at=when, duplicate=False) for when, payload in scheduled
    ]
    extras: list[Delivery] = []
    for when, payload in scheduled:
        if rng.random() < duplicate_rate:
            extras.append(
                Delivery(
                    raw=dict(payload),
                    received_at=when + timedelta(seconds=step),
                    duplicate=True,
                )
            )
    merged = deliveries + extras
    merged.sort(
        key=lambda item: (item.received_at, item.duplicate, str(item.raw.get("event_id", "")))
    )
    return tuple(merged)


def ingest_request(
    subscriber: Subscriber,
    body: bytes,
    received_at_header: str | None,
) -> tuple[int, dict[str, Any]]:
    """Score one HTTP delivery without binding a web framework (R7-AC1).

    ``X-Received-At`` is transport metadata. It is not part of the event.
    """
    if received_at_header is None or received_at_header == "":
        return 400, {
            "status": "invalid",
            "event_id": None,
            "errors": ["The header X-Received-At is absent."],
        }
    try:
        received_at = _parse_utc(received_at_header)
    except ValueError:
        return 400, {
            "status": "invalid",
            "event_id": None,
            "errors": ["The header X-Received-At is not a UTC timestamp."],
        }
    result = subscriber.ingest(body, received_at)
    codes: dict[IngestStatus, int] = {
        "accepted": 202,
        "duplicate": 200,
        "invalid": 400,
        "integrity_error": 409,
    }
    return codes[result.status], {
        "status": result.status,
        "event_id": result.event_id,
        "errors": list(result.errors),
    }


def http_app(subscriber: Subscriber) -> Any:
    """Optional HTTP receiver. Raises if starlette is not installed (R7-AC1)."""
    try:
        applications = importlib.import_module("starlette.applications")
        responses = importlib.import_module("starlette.responses")
        routing = importlib.import_module("starlette.routing")
    except ImportError as exc:
        raise RuntimeError("starlette is not installed; the HTTP receiver stays off.") from exc

    async def post_event(request: Any) -> Any:
        body = await request.body()
        header = request.headers.get("x-received-at")
        code, payload = ingest_request(
            subscriber, body, header if isinstance(header, str) else None
        )
        return responses.JSONResponse(payload, status_code=code)

    return applications.Starlette(routes=[routing.Route("/events", post_event, methods=["POST"])])


def _parse_raw(raw: Mapping[str, Any] | str | bytes) -> dict[str, Any] | None:
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, bytes):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
    else:
        text = raw
    try:
        loaded = json.loads(text)
    except json.JSONDecodeError:
        return None
    if isinstance(loaded, dict):
        return cast(dict[str, Any], loaded)
    return None


def _canonical(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _parse_utc(value: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("timestamp must be UTC and end with Z")
    try:
        parsed = datetime.fromisoformat(value[:-1])
    except ValueError as exc:
        raise ValueError("timestamp is not valid") from exc
    if parsed.tzinfo is not None:
        raise ValueError("timestamp must not carry an offset before Z")
    return parsed.replace(tzinfo=UTC)


def _format_utc(value: datetime) -> str:
    text = value.astimezone(UTC).isoformat(timespec="microseconds")
    if text.endswith("+00:00"):
        text = text[: -len("+00:00")] + "Z"
    return text


def _as_utc(value: Any, field: str) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError(f"{field} must be timezone-aware")
        return value.astimezone(UTC)
    if isinstance(value, str):
        return _parse_utc(value)
    raise ValueError(f"{field} must be a UTC timestamp")


def _percentile(values: Sequence[float], percent: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * (percent / 100.0)
    low = int(rank)
    high = int(rank) if rank == int(rank) else int(rank) + 1
    if low == high:
        return ordered[low]
    weight = rank - low
    return ordered[low] * (1.0 - weight) + ordered[high] * weight


def _read_complete_lines(path: Path, offset: int) -> tuple[list[str], int]:
    data = path.read_bytes()
    if offset > len(data):
        return [], offset
    chunk = data[offset:]
    if b"\n" not in chunk:
        return [], offset
    last = chunk.rfind(b"\n")
    consumed = chunk[: last + 1]
    text = consumed.decode("utf-8")
    lines = [line for line in text.splitlines() if line.strip()]
    return lines, offset + len(consumed)
