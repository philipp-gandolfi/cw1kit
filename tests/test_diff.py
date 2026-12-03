"""MODEL tests for golden equality, altered native files and human reports (R6-AC6)."""

from __future__ import annotations

import csv
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from cw1kit.diff import (
    SCOPE_COLUMNS,
    STEP_COLUMNS,
    compare_scopes,
    compare_steps,
    parallel_run_verdict,
    write_csv,
    write_markdown,
)
from cw1kit.measure import ScopeResult as ScopeStub
from cw1kit.measure import StepResult as StepStub

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests/golden"
STEPS = GOLDEN / "expected-step-classification.csv"
RATES = GOLDEN / "expected-rates.csv"


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as source:
        return list(csv.DictReader(source))


def _write(path: Path, columns: tuple[str, ...], rows: list[dict[str, str]]) -> Path:
    with path.open("w", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_golden_steps_and_scopes_against_themselves_pass(tmp_path: Path) -> None:
    steps = compare_steps(STEPS, _rows(STEPS))
    scopes = compare_scopes(RATES, _rows(RATES))
    verdict = parallel_run_verdict(steps)
    assert verdict.status == "PASS" and verdict.inspected == verdict.matched == 128
    assert verdict.agreement == 1.0 and verdict.differences == ()
    assert verdict.wilson_95 is not None
    assert verdict.wilson_95[0] == pytest.approx(128 / (128 + 1.959963984540054**2))
    assert verdict.wilson_95[1] == pytest.approx(1.0)
    assert len(scopes.keys) == len(scopes.matched_keys) == 11
    assert scopes.differences == ()
    for report in (steps, scopes, verdict):
        write_markdown(report, tmp_path / "report.md")
        write_csv(report, tmp_path / "report.csv")
        assert "PASS" in (tmp_path / "report.md").read_text()
        assert _rows(tmp_path / "report.csv")[0]["status"] == "PASS"


def test_changed_step_reports_the_correct_line_and_golden_description(tmp_path: Path) -> None:
    oracle = _rows(STEPS)
    altered = [dict(row) for row in oracle]
    index = next(i for i, row in enumerate(altered) if row["case_ref"] == "C03")
    altered[index]["classification"] = "touchless"
    path = _write(tmp_path / "native.csv", STEP_COLUMNS, altered)
    report = compare_steps(path, oracle)
    assert len(report.differences) == 1
    item = report.differences[0]
    assert item.line == index + 2 and item.column == "classification"
    assert item.key == ("MODEL-A", "J-MODEL-0002", "rate")
    assert item.native == "touchless" and item.oracle == "manual"
    assert item.case_ref == "C03" and "a person approves" in item.case_description
    verdict = parallel_run_verdict(report)
    assert verdict.status == "FAIL" and verdict.matched == 127
    write_markdown(verdict, tmp_path / "report.md")
    write_csv(verdict, tmp_path / "report.csv")
    assert "C03" in (tmp_path / "report.md").read_text()
    evidence = _rows(tmp_path / "report.csv")
    assert evidence[1]["line"] == str(index + 2)
    assert evidence[1]["native"] == "touchless" and evidence[1]["oracle"] == "manual"


def test_scope_percentages_are_exact_decimals_without_float_tolerance(tmp_path: Path) -> None:
    oracle = _rows(RATES)
    changed = [dict(row) for row in oracle]
    changed[0]["touchless_rate_pct"] = "90.800"
    path = _write(tmp_path / "native.csv", SCOPE_COLUMNS, changed)
    assert compare_scopes(path, oracle).differences == ()
    changed[0]["touchless_rate_pct"] = "90.8000000000000000000000000000001"
    _write(path, SCOPE_COLUMNS, changed)
    item = compare_scopes(path, oracle).differences[0]
    assert item.line == 2 and item.column == "touchless_rate_pct"
    assert item.key == ("2026-W49", "MODEL-A", "all_standard")
    changed[0]["touchless_rate_pct"] = "NaN"
    _write(path, SCOPE_COLUMNS, changed)
    assert any(
        "finite" in item.message or "between" in item.message
        for item in compare_scopes(path, oracle).differences
    )


def test_model_dataclass_adapters_preserve_boolean_none_and_decimal_types(tmp_path: Path) -> None:
    first = _rows(STEPS)[0]
    step = StepStub(
        first["job_key"],
        first["company_code"],
        first["product_class"],
        first["iso_week"],
        True,
        first["step_code"],
        first["classification"],
        first["touchless_actor"],
        0,
        False,
        False,
        first["case_ref"],
    )
    path = _write(tmp_path / "step.csv", STEP_COLUMNS, [first])
    assert parallel_run_verdict(compare_steps(path, [step])).status == "PASS"
    first["classification"] = "unknown"
    first["touchless_actor"] = ""
    _write(path, STEP_COLUMNS, [first])
    assert (
        parallel_run_verdict(
            compare_steps(path, [replace(step, classification="unknown", touchless_actor=None)])
        ).status
        == "PASS"
    )
    scope = ScopeStub(
        "2026-W49", "MODEL-A", "all_standard", 0, 0, 0, 0, 0, 0, 0, 0, None, None, 0, 0
    )
    record = {column: "0" for column in SCOPE_COLUMNS}
    record.update(
        iso_week="2026-W49",
        company_code="MODEL-A",
        scope="all_standard",
        touchless_rate_pct="",
        evidence_coverage_pct="",
    )
    path = _write(tmp_path / "scope.csv", SCOPE_COLUMNS, [record])
    assert compare_scopes(path, [scope]).differences == ()
    scope = replace(
        scope,
        applicable_steps=1,
        touchless=1,
        touchless_by_system=1,
        touchless_rate_pct=Decimal("100.0"),
        evidence_coverage_pct=Decimal("100.0"),
    )
    record.update(
        applicable_steps="1",
        touchless="1",
        touchless_by_system="1",
        touchless_rate_pct="100.000",
        evidence_coverage_pct="100",
    )
    _write(path, SCOPE_COLUMNS, [record])
    assert compare_scopes(path, [scope]).differences == ()


def test_row_order_is_irrelevant_but_absent_extra_and_duplicate_rows_fail(tmp_path: Path) -> None:
    oracle = _rows(STEPS)
    path = _write(tmp_path / "native.csv", STEP_COLUMNS, list(reversed(oracle)))
    assert parallel_run_verdict(compare_steps(path, oracle)).status == "PASS"
    extra = {**oracle[0], "job_key": "J-MODEL-EXTRA"}
    _write(path, STEP_COLUMNS, [*oracle[1:], extra, oracle[1]])
    report = compare_steps(path, oracle)
    verdict = parallel_run_verdict(report)
    assert verdict.status == "FAIL"
    assert any(
        item.native is None and item.key[1] == oracle[0]["job_key"] for item in report.differences
    )
    assert any(item.oracle is None and "EXTRA" in "/".join(item.key) for item in report.differences)
    assert any(item.native == "duplicate" and item.line == 130 for item in report.differences)


def test_inspected_subset_is_explicit_and_never_hides_global_file_defects(tmp_path: Path) -> None:
    oracle = _rows(STEPS)
    altered = [dict(row) for row in oracle]
    altered[1]["classification"] = "manual"
    path = _write(tmp_path / "native.csv", STEP_COLUMNS, altered)
    report = compare_steps(path, oracle)
    key = ("MODEL-A", "J-MODEL-0001", "order_intake")
    verdict = parallel_run_verdict(report, [key])
    assert verdict.status == "PASS" and verdict.inspected == 1
    assert verdict.wilson_95 is not None and verdict.wilson_95[0] == pytest.approx(0.2065493144)
    assert parallel_run_verdict(report, []).status == "FAIL"
    assert parallel_run_verdict(report, [("MODEL-A", "J-MODEL-ABSENT", "rate")]).status == "FAIL"
    with pytest.raises(ValueError, match="unique"):
        parallel_run_verdict(report, [key, key])
    with path.open("a") as destination:
        destination.write("MODEL malformed\n")
    assert parallel_run_verdict(compare_steps(path, oracle), [key]).status == "FAIL"
    with pytest.raises(ValueError, match="step comparison"):
        parallel_run_verdict(compare_scopes(RATES, _rows(RATES)))


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("in_target_week", "True"),
        ("classification", "automatic"),
        ("touchless_actor", "human"),
        ("human_events", "-1"),
        ("iso_week", "2026-W99"),
        ("product_class", "MODEL-invalid"),
        ("step_code", "MODEL-invalid"),
        ("company_code", ""),
    ],
)
def test_invalid_native_cells_fail_with_the_correct_line(
    tmp_path: Path, column: str, value: str
) -> None:
    oracle = _rows(STEPS)
    changed = [dict(row) for row in oracle]
    changed[0][column] = value
    report = compare_steps(_write(tmp_path / "native.csv", STEP_COLUMNS, changed), oracle)
    assert any(item.column == column and item.line == 2 for item in report.differences)
    assert parallel_run_verdict(report).status == "FAIL"


def test_header_unreadable_empty_and_invalid_oracle_inputs(tmp_path: Path) -> None:
    path = tmp_path / "native.csv"
    path.write_text("MODEL,header\n")
    report = compare_steps(path, _rows(STEPS))
    assert report.differences[0].line == 1 and report.differences[0].column == "header"
    assert parallel_run_verdict(report).status == "FAIL"
    assert parallel_run_verdict(compare_steps(tmp_path / "absent", _rows(STEPS))).status == "FAIL"
    _write(path, STEP_COLUMNS, [])
    verdict = parallel_run_verdict(compare_steps(path, []))
    assert verdict.status == "FAIL" and verdict.agreement is None and verdict.wilson_95 is None
    write_markdown(verdict, tmp_path / "report.md")
    assert "No inspected" in (tmp_path / "report.md").read_text()
    with pytest.raises(ValueError, match="columns"):
        compare_steps(path, [{"MODEL": "MODEL"}])
    with pytest.raises(ValueError, match="unique"):
        compare_steps(path, [_rows(STEPS)[0], _rows(STEPS)[0]])
    with pytest.raises(TypeError, match="dataclass"):
        compare_steps(path, ["MODEL"])


def test_reports_escape_table_cells_and_spreadsheet_formulas(tmp_path: Path) -> None:
    oracle = _rows(STEPS)
    changed = [dict(row) for row in oracle]
    changed[0]["case_ref"] = "=MODEL|\nVALUE"
    path = _write(tmp_path / "native.csv", STEP_COLUMNS, changed)
    report = compare_steps(path, oracle)
    write_markdown(report, tmp_path / "report.md")
    write_csv(report, tmp_path / "report.csv")
    assert "=MODEL\\| VALUE" in (tmp_path / "report.md").read_text()
    assert _rows(tmp_path / "report.csv")[1]["native"] == "'=MODEL|\nVALUE"
