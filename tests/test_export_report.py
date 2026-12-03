"""The export check names line, field, rule and expectation, and never copies a value."""

from __future__ import annotations

from pathlib import Path

import pytest

from cw1kit.cli import main
from cw1kit.report import bundled_schema_path, check_export, render_markdown

ROOT = Path(__file__).resolve().parents[1]
EXPORTS = ROOT / "examples" / "exports"
VALID = EXPORTS / "valid-export.jsonl"
BROKEN = EXPORTS / "broken-export.jsonl"


def test_the_bundled_contract_is_the_published_contract() -> None:
    bundled = bundled_schema_path().read_bytes()
    published = (ROOT / "contract" / "step-event.schema.json").read_bytes()
    assert bundled == published


def test_the_valid_export_passes_with_no_finding() -> None:
    check = check_export(VALID)
    assert check.passed
    assert check.events == 8
    assert check.rows == ()
    assert "**PASS**" in render_markdown(check)


def test_the_broken_export_names_each_violation_by_line_field_and_rule() -> None:
    check = check_export(BROKEN)
    found = {(row.line, row.field, row.rule) for row in check.rows}
    assert found == {
        (2, "/", "schema.required"),
        (3, "/occurred_at", "schema.pattern"),
        (4, "/", "schema.additionalProperties"),
        (4, "/sell_amount", "payload.amount"),
        (4, "/sell_amount", "payload.commercial_value"),
        (5, "/actor_id", "schema.pattern"),
        (5, "/actor_id", "payload.probable_person_name"),
        (6, "(event)", "event.id_conflict"),
    }
    assert not check.passed
    assert check.errors == 8


@pytest.mark.parametrize(
    ("line", "rule", "expected"),
    [
        (2, "schema.required", "required field missing: reason_code"),
        (3, "schema.pattern", "UTC time with a trailing Z"),
        (4, "schema.additionalProperties", "not allowed here: sell_amount"),
        (5, "schema.pattern", "never a person's name"),
        (6, "event.id_conflict", "an event ID is never reused"),
    ],
)
def test_the_report_states_what_the_contract_expects(line: int, rule: str, expected: str) -> None:
    rows = [row for row in check_export(BROKEN).rows if row.line == line and row.rule == rule]
    assert len(rows) == 1
    assert expected in rows[0].expected


def test_the_report_never_copies_a_rejected_value() -> None:
    report = render_markdown(check_export(BROKEN))
    for value in ("1250.00", "Jane Example", "2026-12-02T09:05:00"):
        assert value not in report


def test_the_command_line_writes_the_report_and_sets_the_exit_code(tmp_path: Path) -> None:
    out = tmp_path / "report.md"
    assert main(["check-export", str(VALID), "--report", str(out)]) == 0
    assert "**PASS**" in out.read_text(encoding="utf-8")
    assert main(["check-export", str(BROKEN), "--report", str(out)]) == 1
    text = out.read_text(encoding="utf-8")
    assert "**FAIL**, 8 errors" in text
    assert "| 3 | `/occurred_at` | `schema.pattern` |" in text
