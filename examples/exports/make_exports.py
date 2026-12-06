"""Write the three example exports in this folder.

Both files hold fictional step events (MODEL) for Kinward Freight, the fictional forwarder of
Control Before Scale. valid-export.jsonl follows the step-event contract 0.1.0.
broken-export.jsonl repeats a similar job with six deliberate faults, one per line, so the
report shows each rule the kit enforces. handover-gap-export.jsonl shows an order that sales
has taken and operations has not picked up. Run from the repository root:

    python examples/exports/make_exports.py
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAMESPACE = uuid.UUID("6f1d3a52-6b0f-4c8e-9a51-0c1f0e7b2d11")
COMMON = {"schema_version": "0.1.0", "company_code": "MODEL-KF", "product_class": "general_cargo"}


def event_id(job: str, n: int) -> str:
    return str(uuid.uuid5(NAMESPACE, f"{job}/{n}"))


def event(job: str, n: int, **fields: object) -> dict[str, object]:
    return {"event_id": event_id(job, n), **COMMON, "job_key": job, **fields}


def valid_export() -> list[dict[str, object]]:
    job = "J-MODEL-0101"
    return [
        event(
            job,
            1,
            event_type="step.completed",
            step_code="order_intake",
            actor_type="agent",
            actor_id="agent:intake-reader",
            occurred_at="2026-12-01T07:07:00Z",
            source_lane="ai_inbox",
            evidence_reference="cw1-ref:MODEL/J0101/intake-source",
        ),
        event(
            job,
            2,
            event_type="step.completed",
            step_code="rate",
            actor_type="system",
            actor_id="svc:rate-engine",
            occurred_at="2026-12-01T07:12:00Z",
            source_lane="workflow",
        ),
        event(
            job,
            3,
            event_type="step.exception",
            step_code="carrier_booking",
            actor_type="system",
            actor_id="svc:booking",
            occurred_at="2026-12-01T08:30:00Z",
            source_lane="carrier_feed",
            reason_code="MODEL-07",
            reason_set_version="MODEL-RS-1",
            reason_family="external_party",
            blocking=True,
        ),
        event(
            job,
            4,
            event_type="step.completed",
            step_code="carrier_booking",
            actor_type="human",
            actor_id="role:operator",
            occurred_at="2026-12-01T09:05:00Z",
            source_lane="manual",
            reason_code="MODEL-03",
            reason_set_version="MODEL-RS-1",
            reason_family="external_party",
        ),
        event(
            job,
            5,
            event_type="step.evidence",
            step_code="documents",
            actor_type="agent",
            actor_id="agent:document-reader",
            occurred_at="2026-12-01T10:20:00Z",
            source_lane="ai_inbox",
            evidence_reference="cw1-ref:MODEL/J0101/bl-draft",
        ),
        event(
            job,
            6,
            event_type="step.completed",
            step_code="documents",
            actor_type="system",
            actor_id="svc:workflow",
            occurred_at="2026-12-01T10:21:00Z",
            source_lane="workflow",
        ),
        event(
            job,
            7,
            event_type="step.applicable",
            step_code="customs_data",
            actor_type="system",
            actor_id="svc:rules",
            occurred_at="2026-12-01T10:22:00Z",
            source_lane="workflow",
            applicable=False,
            rule_version="MODEL-R8-1",
        ),
        event(
            job,
            8,
            event_type="step.completed",
            step_code="invoice",
            actor_type="human",
            actor_id="role:billing",
            occurred_at="2026-12-01T15:40:00Z",
            source_lane="manual",
            reason_code="MODEL-11",
            reason_set_version="MODEL-RS-1",
            reason_family="rule_not_met",
        ),
    ]


def broken_export() -> list[dict[str, object]]:
    job = "J-MODEL-0102"
    first = event(
        job,
        1,
        event_type="step.completed",
        step_code="order_intake",
        actor_type="agent",
        actor_id="agent:intake-reader",
        occurred_at="2026-12-02T07:07:00Z",
        source_lane="edi_api",
    )
    return [
        # 1 valid
        first,
        # 2 a person completes a step without saying why
        event(
            job,
            2,
            event_type="step.completed",
            step_code="rate",
            actor_type="human",
            actor_id="role:operator",
            occurred_at="2026-12-02T07:20:00Z",
            source_lane="manual",
        ),
        # 3 local time without a zone
        event(
            job,
            3,
            event_type="step.completed",
            step_code="carrier_booking",
            actor_type="system",
            actor_id="svc:booking",
            occurred_at="2026-12-02T09:05:00",
            source_lane="carrier_feed",
        ),
        # 4 a commercial amount travels with the event
        event(
            job,
            4,
            event_type="step.completed",
            step_code="documents",
            actor_type="system",
            actor_id="svc:workflow",
            occurred_at="2026-12-02T10:21:00Z",
            source_lane="workflow",
            sell_amount="1250.00",
        ),
        # 5 a person's name instead of a role
        event(
            job,
            5,
            event_type="step.completed",
            step_code="status",
            actor_type="human",
            actor_id="Jane Example",
            occurred_at="2026-12-02T11:00:00Z",
            source_lane="manual",
            reason_code="MODEL-02",
            reason_set_version="MODEL-RS-1",
            reason_family="data_unavailable",
        ),
        # 6 the event id of line 1 again, with different content
        {**first, "occurred_at": "2026-12-02T07:09:00Z"},
    ]


def handover_gap_export() -> list[dict[str, object]]:
    """Two jobs: in J-MODEL-0103 sales took the order and no later step ever started;
    J-MODEL-0104 is the normal case, with the booking started within the hour."""
    gap, ok = "J-MODEL-0103", "J-MODEL-0104"
    return [
        event(
            gap,
            1,
            event_type="step.completed",
            step_code="order_intake",
            actor_type="system",
            actor_id="svc:sales-order",
            occurred_at="2026-12-02T15:40:00Z",
            source_lane="workflow",
        ),
        event(
            gap,
            2,
            event_type="step.completed",
            step_code="rate",
            actor_type="system",
            actor_id="svc:rate-engine",
            occurred_at="2026-12-02T15:44:00Z",
            source_lane="workflow",
        ),
        event(
            ok,
            1,
            event_type="step.completed",
            step_code="order_intake",
            actor_type="system",
            actor_id="svc:sales-order",
            occurred_at="2026-12-04T08:10:00Z",
            source_lane="workflow",
        ),
        event(
            ok,
            2,
            event_type="step.completed",
            step_code="carrier_booking",
            actor_type="system",
            actor_id="svc:booking",
            occurred_at="2026-12-04T08:55:00Z",
            source_lane="carrier_feed",
        ),
    ]


def write(name: str, events: list[dict[str, object]]) -> None:
    text = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in events)
    (HERE / name).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    write("valid-export.jsonl", valid_export())
    write("broken-export.jsonl", broken_export())
    write("handover-gap-export.jsonl", handover_gap_export())
    print("wrote valid-export.jsonl, broken-export.jsonl and handover-gap-export.jsonl")
