"""MODEL tests for all Annex D examples and contract edge cases (R6, R7)."""

from __future__ import annotations

import csv
import json
import re
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest

from cw1kit.contract import (
    Finding,
    guard_payload,
    lint_charter,
    validate_events,
    validate_reason_mapping,
)
from cw1kit.model import Event as EventStub

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "contract/step-event.schema.json"
EXAMPLES = ROOT / "contract/examples"
FAMILIES = ROOT / "contract/reason-families.yaml"


def _event() -> dict[str, object]:
    return cast(
        dict[str, object], json.loads((EXAMPLES / "valid/01-agent-completion.json").read_text())
    )


def _events(tmp_path: Path, lines: list[str]) -> Path:
    path = tmp_path / "events.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _expected_examples() -> list[tuple[str, str]]:
    with (EXAMPLES / "expected-results.csv").open(newline="") as source:
        return [(row["file"], row["expected_result"]) for row in csv.DictReader(source)]


@pytest.mark.parametrize(("filename", "expected"), _expected_examples())
def test_all_annex_d_contract_examples(tmp_path: Path, filename: str, expected: str) -> None:
    folder = "valid" if expected == "accept" else "invalid"
    event = json.loads((EXAMPLES / folder / filename).read_text())
    path = _events(tmp_path, [json.dumps(event)])
    findings = validate_events(path, SCHEMA)
    assert all(isinstance(item, Finding) for item in findings)
    assert (not any(item.severity == "error" for item in findings)) == (expected == "accept")
    assert all(item.line == 1 for item in findings)


def test_complete_golden_event_file_is_valid() -> None:
    assert validate_events(ROOT / "tests/golden/events.jsonl", SCHEMA) == []


def test_event_redelivery_is_a_warning_but_id_conflict_is_an_error(tmp_path: Path) -> None:
    original = _event()
    reordered = dict(reversed(list(original.items())))
    changed = {**original, "step_code": "rate"}
    path = _events(tmp_path, [json.dumps(original), json.dumps(reordered), json.dumps(changed)])
    findings = validate_events(path, SCHEMA)
    assert [(item.line, item.rule, item.severity) for item in findings] == [
        (2, "event.redelivery", "warning"),
        (3, "event.id_conflict", "error"),
    ]
    assert "line 1" in findings[1].message


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "{",
        "[]",
        "null",
        '{"event_id":"MODEL","event_id":"MODEL"}',
        '{"x":NaN}',
        '{"x":Infinity}',
        '{"x":1e9999}',
    ],
)
def test_strict_json_and_physical_line_numbers(tmp_path: Path, raw: str) -> None:
    path = _events(tmp_path, [json.dumps(_event()), raw])
    findings = validate_events(path, SCHEMA)
    assert findings and findings[0].line == 2 and findings[0].severity == "error"


def test_impossible_calendar_time_is_rejected_without_echoing_content(tmp_path: Path) -> None:
    event = {**_event(), "occurred_at": "2026-02-30T09:00:00Z", "actor_id": "role:modela.modelb"}
    findings = validate_events(_events(tmp_path, [json.dumps(event)]), SCHEMA)
    assert {item.rule for item in findings} >= {
        "event.calendar_time",
        "payload.probable_person_name",
    }
    assert all("modela.modelb" not in item.message for item in findings)


@pytest.mark.parametrize(
    ("key", "value", "rule"),
    [
        ("correlation_id", "USD 123.45", "currency"),
        ("job_key", "1234.50", "amount"),
        ("actor_id", "MODEL@example.invalid", "email"),
        ("correlation_id", "+41 79 000 00 00", "phone"),
        ("job_key", "CH93 0000 0000 0000 0000 0", "iban"),
        ("actor_id", "Modela Modelb", "probable_person_name"),
        ("actor_id", "role:modela.modelb", "probable_person_name"),
        ("job_key", "Modela.Modelb", "probable_person_name"),
        ("correlation_id", "Modela-Modelb", "probable_person_name"),
        ("sell_amount", 123.45, "commercial_value"),
    ],
)
def test_guard_payload_detects_sensitive_content(key: str, value: object, rule: str) -> None:
    findings = guard_payload({key: value})
    assert any(item.rule == f"payload.{rule}" and item.path == f"/{key}" for item in findings)
    assert all(item.line is None for item in findings)


def test_payload_guard_traverses_nested_text_and_accepts_the_model_boundary() -> None:
    findings = guard_payload({"MODEL": [{"note": "EUR 12.50"}]})
    assert any(item.path == "/MODEL/0/note" for item in findings)
    event = _event()
    stub = EventStub(
        event_id=str(event["event_id"]),
        schema_version=str(event["schema_version"]),
        event_type=str(event["event_type"]),
        job_key=str(event["job_key"]),
        company_code=str(event["company_code"]),
        product_class=str(event["product_class"]),
        step_code=str(event["step_code"]),
        actor_type=str(event["actor_type"]),
        actor_id=str(event["actor_id"]),
        occurred_at=datetime(2026, 12, 1, 7, 7, tzinfo=UTC),
    )
    assert guard_payload(stub) == []
    assert stub.to_dict()["occurred_at"] == "2026-12-01T07:07:00Z"


def test_invalid_and_external_schemas_fail_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(*args: object, **kwargs: object) -> None:
        raise AssertionError("Network access is forbidden in tests.")

    monkeypatch.setattr(socket.socket, "connect", refused)
    path = _events(tmp_path, [json.dumps(_event())])
    schema = tmp_path / "schema.json"
    for text in ("{", "[]", '{"type":"MODEL-invalid-type"}'):
        schema.write_text(text)
        assert validate_events(path, schema)[0].rule == "schema.invalid"
    schema.write_text('{"$ref":"https://example.invalid/MODEL.json"}')
    assert validate_events(path, schema)[0].rule == "schema.external_reference"
    assert validate_events(tmp_path / "absent", SCHEMA)[0].rule == "io.read"
    assert validate_events(path, tmp_path / "absent")[0].rule == "schema.invalid"


def test_invalid_local_schema_reference_is_a_finding(tmp_path: Path) -> None:
    path = _events(tmp_path, [json.dumps(_event())])
    schema = tmp_path / "schema.json"
    schema.write_text('{"$ref":"#/$defs/MODEL-absent"}')
    assert validate_events(path, schema)[0].rule == "schema.evaluation"
    schema.write_text('{"$schema":"http://json-schema.org/draft-07/schema#"}')
    assert validate_events(path, schema)[0].rule == "schema.invalid"
    schema.write_text('{"$defs":{"MODEL":{"type":"object"}},"$ref":"#/$defs/MODEL"}')
    assert validate_events(path, schema) == []


def _mapping(tmp_path: Path, rows: list[tuple[str, str, str, str]]) -> Path:
    path = tmp_path / "mapping.csv"
    with path.open("w", newline="") as destination:
        writer = csv.writer(destination)
        writer.writerow(("customer_code", "customer_label", "reason_family", "reason_set_version"))
        writer.writerows(rows)
    return path


def test_reason_templates_and_golden_mapping_conform() -> None:
    for path in (
        ROOT / "contract/reason-code-mapping.template.csv",
        ROOT / "tests/golden/reason-set.MODEL.csv",
    ):
        assert validate_reason_mapping(path, FAMILIES) == []


def test_reason_renaming_and_remapping_require_a_new_version(tmp_path: Path) -> None:
    first = ("MODEL-1", "MODEL label", "data_conflict", "MODEL-V1")
    changed = ("MODEL-1", "MODEL changed", "rule_not_met", "MODEL-V1")
    findings = validate_reason_mapping(_mapping(tmp_path, [first, changed, first]), FAMILIES)
    assert [(item.line, item.rule) for item in findings] == [
        (3, "reason.version_required"),
        (4, "reason.duplicate"),
    ]
    changed = (*changed[:3], "MODEL-V2")
    assert validate_reason_mapping(_mapping(tmp_path, [first, changed]), FAMILIES) == []


def test_reason_unknown_family_invalid_rows_and_empty_ledger(tmp_path: Path) -> None:
    path = _mapping(tmp_path, [("MODEL-1", "MODEL", "MODEL-UNKNOWN", "MODEL-V1")])
    assert validate_reason_mapping(path, FAMILIES)[0].rule == "reason.unknown_family"
    path = _mapping(tmp_path, [("", "MODEL", "data_conflict", "MODEL-V1")])
    assert validate_reason_mapping(path, FAMILIES)[0].rule == "reason.empty_or_padded"
    assert validate_reason_mapping(_mapping(tmp_path, []), FAMILIES)[0].rule == "reason.empty"
    path.write_text("customer_code,customer_code\nMODEL,MODEL\n")
    assert validate_reason_mapping(path, FAMILIES)[0].rule == "reason.header"
    path = _mapping(tmp_path, [])
    with path.open("a") as destination:
        destination.write("MODEL,MODEL\n")
    assert any(item.rule == "reason.row" for item in validate_reason_mapping(path, FAMILIES))
    assert validate_reason_mapping(tmp_path / "absent", FAMILIES)[0].rule == "reason.read"


def test_invalid_family_file_never_looks_valid(tmp_path: Path) -> None:
    families = tmp_path / "families.yaml"
    path = _mapping(tmp_path, [("MODEL-1", "MODEL", "data_conflict", "MODEL-V1")])
    for body in (
        "",
        "[",
        "families: []\n",
        "families:\n  - code: data_conflict\n  - code: data_conflict\n",
    ):
        families.write_text(body)
        assert any(item.severity == "error" for item in validate_reason_mapping(path, families))


def test_charter_reports_every_open_token_at_its_physical_line() -> None:
    path = ROOT / "measurement/measurement-charter.template.yaml"
    findings = lint_charter(path)
    expected = [
        (index, len(re.findall(r"\bOPEN\b", line)))
        for index, line in enumerate(path.read_text().splitlines(), 1)
    ]
    assert [item.line for item in findings if item.rule == "charter.open"] == [
        index for index, count in expected for _ in range(count)
    ]
    assert not any(item.severity == "error" for item in findings)


def test_charter_separates_version_domains_and_detects_conflicts(tmp_path: Path) -> None:
    path = tmp_path / "charter.yaml"
    path.write_text(
        'charter_version: MODEL-1\ncontract_version: 0.1.0\ndefinition_version: "1"\n'
        "frozen:\n  step_definitions: contract/steps.yaml, contract version 0.1.0\n"
        "  measure_definitions: measurement/measures.yaml, definition version 1\n"
    )
    assert lint_charter(path) == []
    with path.open("a") as destination:
        destination.write("schema_version: 0.2.0\ncharter_version: MODEL-2\n")
    findings = lint_charter(path)
    assert {item.rule for item in findings} == {"yaml.duplicate_key", "charter.version_conflict"}
    assert {item.line for item in findings if item.rule == "charter.version_conflict"} == {7, 8}


@pytest.mark.parametrize("body", ["[", "", "[]", "a: &MODEL {b: 1}\nc: *MODEL\n"])
def test_charter_refuses_invalid_or_aliased_yaml(tmp_path: Path, body: str) -> None:
    path = tmp_path / "charter.yaml"
    path.write_text(body)
    assert any(item.severity == "error" for item in lint_charter(path))
    assert lint_charter(tmp_path / "absent")[0].rule == "charter.read"
