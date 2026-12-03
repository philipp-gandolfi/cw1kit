"""Export check: one JSONL export in, one readable report out.

The adapter reads an export of step events, runs the contract checks of cw1kit.contract and
names, for every violation, the line, the field, the rule and what the contract expects.
Like the findings it is built from, the report never copies a rejected value. It names the
field; the export holds the content.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from cw1kit.contract import Finding, validate_events

BUNDLED_SCHEMA = "step-event-0.1.0.schema.json"

#: What a field must look like, in words, for fields the schema constrains by pattern.
PATTERN_HINTS: dict[str, str] = {
    "event_id": "a lowercase UUID",
    "overrides_event_id": "the lowercase UUID of the completion it overrides",
    "corrects_event_id": "the lowercase UUID of the event it corrects",
    "occurred_at": "UTC time with a trailing Z, for example 2026-12-01T07:07:00Z",
    "actor_id": (
        "role:, svc: or agent: followed by an id, for example role:operator; never a person's name"
    ),
    "evidence_reference": "a reference of the form cw1-ref:<path>",
    "job_key": "1 to 64 letters, digits or . _ : -",
    "company_code": "1 to 32 letters, digits or . _ -",
    "correlation_id": "1 to 64 letters, digits or . _ : -",
    "reason_code": "1 to 32 letters, digits or . _ -",
    "reason_set_version": "1 to 32 letters, digits or . _ -",
    "rule_version": "1 to 32 letters, digits or . _ -",
}

#: What the default grant allows instead, per payload rule of cw1kit.contract.guard_payload.
PAYLOAD_HINTS: dict[str, str] = {
    "payload.commercial_value": (
        "no prices, amounts or currencies in the event; they stay in the system of record"
    ),
    "payload.amount": "no amounts in the event; they stay in the system of record",
    "payload.currency": "no currency content in the event",
    "payload.email": "no e-mail addresses in the event",
    "payload.phone": "no phone numbers in the event",
    "payload.iban": "no bank account numbers in the event",
    "payload.probable_person_name": "a role, service or agent id instead of a person's name",
}

EVENT_HINTS: dict[str, str] = {
    "event.id_conflict": "a new event ID for new content; an event ID is never reused",
    "event.redelivery": "nothing; an identical redelivery is allowed and counted once",
}


@dataclass(frozen=True)
class Row:
    line: int | None
    field: str
    rule: str
    problem: str
    expected: str
    severity: str


@dataclass(frozen=True)
class ExportCheck:
    export: Path
    schema: Path
    contract_version: str
    events: int
    rows: tuple[Row, ...]

    @property
    def errors(self) -> int:
        return sum(1 for row in self.rows if row.severity == "error")

    @property
    def warnings(self) -> int:
        return sum(1 for row in self.rows if row.severity == "warning")

    @property
    def passed(self) -> bool:
        return self.errors == 0


def bundled_schema_path() -> Path:
    """The step-event contract that ships with the package."""
    return Path(str(resources.files("cw1kit").joinpath("schemas", BUNDLED_SCHEMA)))


_POINTER = re.compile(r"^(/[^:]*): (.*)$", re.S)


def split_message(message: str) -> tuple[str, str]:
    """Findings put the JSON pointer of the field in front of the message: '/field: text'."""
    match = _POINTER.match(message)
    return (match.group(1), match.group(2)) if match else ("", message)


def _field_name(pointer: str) -> str:
    parts = [part for part in pointer.split("/") if part]
    return parts[0] if parts else ""


def _schema_errors(event: dict[str, Any], schema: dict[str, Any]) -> list[Any]:
    return list(Draft202012Validator(schema).iter_errors(event))


def _expected(finding: Finding, pointer: str, event: Any, schema: dict[str, Any]) -> str:
    rule = finding.rule
    if rule in PAYLOAD_HINTS:
        return PAYLOAD_HINTS[rule]
    if rule in EVENT_HINTS:
        return EVENT_HINTS[rule]
    if not rule.startswith("schema.") or not isinstance(event, dict):
        return problem_text(finding)
    keyword = rule.split(".", 1)[1]
    name = _field_name(pointer)
    properties: dict[str, Any] = schema.get("properties", {})
    errors = _schema_errors(event, schema)
    if keyword == "required":
        missing: list[str] = []
        for error in errors:
            if error.validator == "required" and isinstance(error.instance, dict):
                missing += [
                    p for p in error.validator_value if p not in error.instance and p not in missing
                ]
        return "required field missing: " + ", ".join(missing) if missing else problem_text(finding)
    if keyword == "additionalProperties":
        extra = sorted(key for key in event if key not in properties)
        return "only fields of the contract; not allowed here: " + ", ".join(extra)
    if keyword == "enum" and name in properties and "enum" in properties[name]:
        return "one of: " + ", ".join(str(value) for value in properties[name]["enum"])
    if keyword == "const":
        for error in errors:
            if (
                error.validator == "const"
                and _field_name("/" + "/".join(map(str, error.absolute_path))) == name
            ):
                return f"{name} = {error.validator_value}"
    if keyword == "pattern" and name in PATTERN_HINTS:
        return PATTERN_HINTS[name]
    if keyword == "pattern" and name in properties and "pattern" in properties[name]:
        return f"matches {properties[name]['pattern']}"
    return problem_text(finding)


def problem_text(finding: Finding) -> str:
    return split_message(finding.message)[1]


def _read_events(path: Path) -> dict[int, Any]:
    events: dict[int, Any] = {}
    for number, text in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        if text.strip():
            try:
                events[number] = json.loads(text)
            except json.JSONDecodeError:
                events[number] = None
    return events


def check_export(export: Path, schema: Path | None = None) -> ExportCheck:
    """Run every contract check on one export and explain each finding."""
    schema_path = schema or bundled_schema_path()
    schema_doc = json.loads(schema_path.read_text(encoding="utf-8-sig"))
    events = _read_events(export)
    rows: list[Row] = []
    for finding in validate_events(export, schema_path):
        pointer, problem = split_message(finding.message)
        rows.append(
            Row(
                line=finding.line,
                field=pointer or "(event)",
                rule=finding.rule,
                problem=problem,
                expected=_expected(finding, pointer, events.get(finding.line or 0), schema_doc),
                severity=finding.severity,
            )
        )
    version = str(
        schema_doc.get("properties", {}).get("schema_version", {}).get("const", "unknown")
    )
    return ExportCheck(export, schema_path, version, len(events), tuple(rows))


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(check: ExportCheck) -> str:
    result = "PASS" if check.passed else "FAIL"
    lines = [
        "# Export check",
        "",
        f"- Export: `{check.export.name}`",
        f"- Contract: step-event {check.contract_version}",
        f"- Events read: {check.events}",
        f"- Result: **{result}**, {check.errors} errors, {check.warnings} warnings",
        "",
    ]
    if check.rows:
        lines += [
            "| Line | Field | Rule | What is wrong | What the contract expects |",
            "|---:|---|---|---|---|",
        ]
        for row in check.rows:
            line = "" if row.line is None else str(row.line)
            cells = (
                line,
                f"`{row.field}`",
                f"`{row.rule}`",
                _cell(row.problem),
                _cell(row.expected),
            )
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")
    else:
        lines += ["Every event meets the contract.", ""]
    lines.append(
        "Values are never copied into this report. "
        "It names the line and the field; the export holds the content."
    )
    return "\n".join(lines) + "\n"


def render_text(check: ExportCheck) -> str:
    out = [
        f"{'PASS' if check.passed else 'FAIL'}: {check.export.name}, {check.events} events, "
        f"{check.errors} errors, {check.warnings} warnings"
    ]
    for row in check.rows:
        out.append(f"  line {row.line}: {row.rule} at {row.field}: expected {row.expected}")
    return "\n".join(out)
