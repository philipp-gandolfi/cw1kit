"""Compare external native results with the Annex D oracle (R6-AC6, day 120)."""

from __future__ import annotations

import csv
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, fields, is_dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from math import sqrt
from pathlib import Path
from typing import Literal, cast

STEP_COLUMNS: tuple[str, ...] = (
    "job_key",
    "company_code",
    "product_class",
    "iso_week",
    "in_target_week",
    "step_code",
    "classification",
    "touchless_actor",
    "human_events",
    "open_exception",
    "correction_upgrade",
    "case_ref",
)
SCOPE_COLUMNS: tuple[str, ...] = (
    "iso_week",
    "company_code",
    "scope",
    "jobs",
    "applicable_steps",
    "touchless",
    "manual",
    "unknown",
    "not_applicable",
    "touchless_by_agent",
    "touchless_by_system",
    "touchless_rate_pct",
    "evidence_coverage_pct",
    "correction_upgrades",
    "open_exceptions",
)
RowKey = tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Difference:
    """One native/oracle difference with its physical CSV line (R6-AC6)."""

    path: str
    line: int | None
    key: RowKey
    column: str
    native: str | None
    oracle: str | None
    case_ref: str
    case_description: str
    message: str


@dataclass(frozen=True, slots=True)
class ComparisonReport:
    """Full-row agreement; diagnostics and metadata are compared too (R6-AC6)."""

    kind: Literal["steps", "scopes"]
    path: str
    keys: tuple[RowKey, ...]
    matched_keys: frozenset[RowKey]
    differences: tuple[Difference, ...]


@dataclass(frozen=True, slots=True)
class ParallelVerdict:
    """An inspected step sample and its descriptive Wilson interval (R6-AC6)."""

    status: Literal["PASS", "FAIL"]
    path: str
    inspected: int
    matched: int
    agreement: float | None
    wilson_95: tuple[float, float] | None
    differences: tuple[Difference, ...]


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(int(value))
    return str(value)


def _row_mapping(row: object, columns: tuple[str, ...]) -> dict[str, str]:
    if isinstance(row, Mapping):
        mapping = cast(Mapping[str, object], row)
    elif is_dataclass(row) and not isinstance(row, type):
        mapping = {field.name: cast(object, getattr(row, field.name)) for field in fields(row)}
    else:
        raise TypeError("Oracle rows must be mappings or dataclass instances.")
    if set(mapping) != set(columns):
        raise ValueError("Oracle columns differ from the Annex D contract.")
    return {column: _text(mapping[column]) for column in columns}


def _normalized(column: str, value: str, kind: str) -> str:
    flags = {"in_target_week", "open_exception", "correction_upgrade"}
    counts = {
        "human_events",
        "jobs",
        "applicable_steps",
        "touchless",
        "manual",
        "unknown",
        "not_applicable",
        "touchless_by_agent",
        "touchless_by_system",
        "correction_upgrades",
        "open_exceptions",
    }
    if kind == "steps" and column in flags:
        if value not in {"0", "1"}:
            raise ValueError("A flag must be 0 or 1.")
    elif column in counts:
        if not re.fullmatch(r"\d+", value):
            raise ValueError("A count must be a nonnegative integer.")
        return str(int(value))
    elif column.endswith("_pct"):
        if value == "":
            return value
        try:
            number = Decimal(value)
        except InvalidOperation as exc:
            raise ValueError("A percentage must be a finite decimal or absent.") from exc
        if not number.is_finite() or not 0 <= number <= 100:
            raise ValueError("A percentage must be between 0 and 100.")
        canonical = format(number, "f")
        return canonical.rstrip("0").rstrip(".") if "." in canonical else canonical
    elif column == "classification" and value not in {
        "touchless",
        "manual",
        "unknown",
        "not_applicable",
    }:
        raise ValueError("The classification is not canonical.")
    elif column == "touchless_actor" and value not in {"", "agent", "system"}:
        raise ValueError("The actor must be agent, system or absent.")
    elif column == "product_class" and value not in {"general_cargo", "other", "project"}:
        raise ValueError("The product class is not canonical.")
    elif column == "scope" and value not in {"all_standard", "general_cargo", "other", "project"}:
        raise ValueError("The scope is not canonical.")
    elif column == "step_code" and value not in {
        "order_intake",
        "rate",
        "carrier_booking",
        "documents",
        "status",
        "customs_data",
        "invoice",
        "cost_match",
    }:
        raise ValueError("The step is not canonical.")
    elif column == "iso_week":
        if not re.fullmatch(r"\d{4}-W\d{2}", value):
            raise ValueError("An ISO week is required.")
        date.fromisocalendar(int(value[:4]), int(value[-2:]), 1)
    elif column in {"job_key", "company_code"} and not value:
        raise ValueError("An identity value is required.")
    return value


def _key(row: Mapping[str, str], kind: str) -> RowKey:
    columns = (
        ("company_code", "job_key", "step_code")
        if kind == "steps"
        else ("iso_week", "company_code", "scope")
    )
    return tuple(row[column] for column in columns)


def _cases(path: Path) -> dict[str, str]:
    candidates = (
        path.parent / "README.md",
        Path(__file__).resolve().parents[2] / "tests/golden/README.md",
    )
    for candidate in candidates:
        if not candidate.is_file():
            continue
        result: dict[str, str] = {}
        for line in candidate.read_text(encoding="utf-8").splitlines():
            parts = [part.strip() for part in line.strip().strip("|").split("|")]
            if len(parts) >= 4 and re.fullmatch(r"C\d+", parts[0]):
                result[parts[0]] = f"{parts[1]}: {parts[2]}; expected {parts[3]}"
        if result:
            return result
    return {}


def _compare(
    path: Path, oracle_rows: Sequence[object], kind: Literal["steps", "scopes"]
) -> ComparisonReport:
    columns = STEP_COLUMNS if kind == "steps" else SCOPE_COLUMNS
    oracle: dict[RowKey, dict[str, str]] = {}
    for row in oracle_rows:
        record = _row_mapping(row, columns)
        for column in columns:
            _normalized(column, record[column], kind)
        identity = _key(record, kind)
        if identity in oracle:
            raise ValueError("Oracle keys must be unique.")
        oracle[identity] = record
    descriptions = _cases(path) if kind == "steps" else {}
    differences: list[Difference] = []
    native: dict[RowKey, tuple[int, dict[str, str]]] = {}
    invalid_keys: set[RowKey] = set()

    def add(
        key: RowKey,
        line: int | None,
        column: str,
        actual: str | None,
        expected: str | None,
        message: str,
    ) -> None:
        reference = oracle.get(key, {}).get("case_ref", "")
        differences.append(
            Difference(
                str(path),
                line,
                key,
                column,
                actual,
                expected,
                reference,
                descriptions.get(reference, ""),
                message,
            )
        )

    try:
        with path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.reader(source, strict=True)
            header = next(reader, [])
            if tuple(header) != columns:
                add(
                    (),
                    1,
                    "header",
                    ",".join(header),
                    ",".join(columns),
                    "The CSV header differs from the Annex D columns and order.",
                )
            else:
                while True:
                    line = reader.line_num + 1
                    cells = next(reader, None)
                    if cells is None:
                        break
                    if len(cells) != len(columns):
                        add(
                            (),
                            line,
                            "row",
                            str(len(cells)),
                            str(len(columns)),
                            "The number of cells differs from the header.",
                        )
                        continue
                    record = dict(zip(columns, cells, strict=True))
                    identity = _key(record, kind)
                    if identity in native:
                        invalid_keys.add(identity)
                        add(
                            identity,
                            line,
                            "row",
                            "duplicate",
                            "unique",
                            "The native key occurs more than once.",
                        )
                        continue
                    native[identity] = line, record
                    for column in columns:
                        try:
                            _normalized(column, record[column], kind)
                        except ValueError as exc:
                            invalid_keys.add(identity)
                            add(
                                identity,
                                line,
                                column,
                                record[column],
                                oracle.get(identity, {}).get(column),
                                str(exc),
                            )
    except (OSError, UnicodeError, csv.Error):
        add(
            (),
            None,
            "file",
            "not received completely",
            "readable CSV",
            "The native file cannot be read completely.",
        )

    matched: set[RowKey] = set()
    all_keys = sorted(oracle.keys() | native.keys())
    for identity in all_keys:
        if identity not in native:
            add(identity, None, "row", None, "present", "The native row was not received.")
            continue
        line, actual = native[identity]
        if identity not in oracle:
            add(
                identity,
                line,
                "row",
                "present",
                None,
                "The native row is outside the oracle population.",
            )
            continue
        expected = oracle[identity]
        count_before = len(differences)
        for column in columns:
            try:
                same = _normalized(column, actual[column], kind) == _normalized(
                    column, expected[column], kind
                )
            except ValueError:
                continue  # The precise invalid cell is already reported above.
            if not same:
                add(
                    identity,
                    line,
                    column,
                    actual[column],
                    expected[column],
                    "The native value differs from the oracle.",
                )
        if len(differences) == count_before and identity not in invalid_keys:
            matched.add(identity)
    return ComparisonReport(
        kind, str(path), tuple(all_keys), frozenset(matched), tuple(differences)
    )


def compare_steps(native_csv: Path, oracle_rows: Sequence[object]) -> ComparisonReport:
    """Compare every step column with mappings or model.StepResult rows (R6-AC6).

    Keys are (company_code, job_key, step_code). Oracle defects raise ValueError;
    native defects are report findings, including absent, extra and duplicate rows.
    """
    return _compare(native_csv, oracle_rows, "steps")


def compare_scopes(native_csv: Path, oracle_rows: Sequence[object]) -> ComparisonReport:
    """Compare exact counts and Decimal percentages with ScopeResult rows (R6-AC6).

    Keys are (iso_week, company_code, scope). Numerically identical percentages
    compare equal; no tolerance or extra rounding hides a numerical difference.
    """
    return _compare(native_csv, oracle_rows, "scopes")


def _wilson(matches: int, total: int) -> tuple[float, float] | None:
    if total == 0:
        return None
    z = 1.959963984540054
    proportion = matches / total
    denominator = 1 + z * z / total
    centre = (proportion + z * z / (2 * total)) / denominator
    half = (
        z * sqrt(proportion * (1 - proportion) / total + z * z / (4 * total * total)) / denominator
    )
    return max(0.0, centre - half), min(1.0, centre + half)


def parallel_run_verdict(
    step_report: ComparisonReport, inspected: Collection[RowKey] | None = None
) -> ParallelVerdict:
    """PASS only for a nonempty inspected set with no differences (R6-AC6).

    inspected contains explicit (company_code, job_key, step_code) keys; None
    inspects the union of all keys. Global file defects always fail. All columns
    must agree, so equal class labels alone cannot hide diagnostic differences.
    The 95% Wilson interval is descriptive and assumes independent sampled steps;
    correlated steps or a selected pilot do not establish population coverage.
    Source: Wilson (1927), Probable Inference, the Law of Succession, and
    Statistical Inference, JASA 22(158), 209-212.
    """
    if step_report.kind != "steps":
        raise ValueError("A step comparison is required.")
    keys = set(step_report.keys) if inspected is None else set(inspected)
    if inspected is not None and len(keys) != len(inspected):
        raise ValueError("Inspected keys must be unique.")
    differences = [item for item in step_report.differences if not item.key or item.key in keys]
    for key in sorted(keys - set(step_report.keys)):
        differences.append(
            Difference(
                step_report.path,
                None,
                key,
                "row",
                None,
                None,
                "",
                "",
                "The inspected key is absent from both inputs.",
            )
        )
    if not keys:
        differences.append(
            Difference(
                step_report.path,
                None,
                (),
                "sample",
                None,
                "nonempty",
                "",
                "",
                "No inspected job steps are available.",
            )
        )
    matched = len(keys & step_report.matched_keys)
    return ParallelVerdict(
        "PASS" if keys and not differences and matched == len(keys) else "FAIL",
        step_report.path,
        len(keys),
        matched,
        matched / len(keys) if keys else None,
        _wilson(matched, len(keys)),
        tuple(differences),
    )


def _summary(
    report: ComparisonReport | ParallelVerdict,
) -> tuple[str, str, int, int, float | None, tuple[float, float] | None]:
    if isinstance(report, ParallelVerdict):
        return (
            report.status,
            "steps",
            report.inspected,
            report.matched,
            report.agreement,
            report.wilson_95,
        )
    total = len(report.keys)
    matched = len(report.matched_keys)
    status = "PASS" if total and not report.differences and matched == total else "FAIL"
    return (
        status,
        report.kind,
        total,
        matched,
        matched / total if total else None,
        _wilson(matched, total) if report.kind == "steps" else None,
    )


def _cell(text: object) -> str:
    return str(text).replace("\\", "\\\\").replace("|", "\\|").replace("\r", "").replace("\n", " ")


def write_markdown(report: ComparisonReport | ParallelVerdict, path: Path) -> None:
    """Write a short human report followed by complete difference evidence (R6-AC6)."""
    status, kind, total, matched, agreement, interval = _summary(report)
    lines = [
        f"# Parallel comparison: {status}",
        "",
        f"Compared {total} {kind} rows; {matched} agree in every column.",
    ]
    if agreement is None:
        lines.append("Agreement is not available because no rows were inspected.")
    else:
        lines.append(f"Observed agreement: {agreement:.2%}.")
    if interval is not None:
        lines.extend(
            [
                f"95% Wilson interval: {interval[0]:.2%} to {interval[1]:.2%}.",
                "This interval assumes independent sampled steps; "
                "a selected pilot may not represent other branches.",
            ]
        )
    if report.differences:
        lines.extend(
            [
                "",
                "| Line | Key | Column | Native | Oracle | Case | Description | Finding |",
                "|---|---|---|---|---|---|---|---|",
            ]
        )
        for item in report.differences:
            values = (
                item.line if item.line is not None else "not received",
                "/".join(item.key),
                item.column,
                item.native if item.native is not None else "absent",
                item.oracle if item.oracle is not None else "absent",
                item.case_ref,
                item.case_description,
                item.message,
            )
            lines.append("| " + " | ".join(_cell(value) for value in values) + " |")
    elif total:
        lines.extend(["", "All inspected rows agree with the oracle."])
    else:
        lines.extend(["", "No comparable evidence was received; this is a FAIL."])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _csv_cell(value: object) -> object:
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_csv(report: ComparisonReport | ParallelVerdict, path: Path) -> None:
    """Write summary and differences; neutralize spreadsheet formulas (R6-AC6)."""
    status, kind, total, matched, agreement, interval = _summary(report)
    columns = (
        "record_type",
        "status",
        "kind",
        "path",
        "line",
        "key",
        "column",
        "native",
        "oracle",
        "case_ref",
        "case_description",
        "message",
        "inspected",
        "matched",
        "agreement",
        "wilson_lower",
        "wilson_upper",
    )
    with path.open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=columns)
        writer.writeheader()
        writer.writerow(
            {
                "record_type": "summary",
                "status": status,
                "kind": kind,
                "path": _csv_cell(report.path),
                "inspected": total,
                "matched": matched,
                "agreement": agreement if agreement is not None else "",
                "wilson_lower": interval[0] if interval else "",
                "wilson_upper": interval[1] if interval else "",
            }
        )
        for item in report.differences:
            record: dict[str, object] = {
                "record_type": "difference",
                "status": status,
                "kind": kind,
                "path": item.path,
                "line": item.line,
                "key": "/".join(item.key),
                "column": item.column,
                "native": item.native,
                "oracle": item.oracle,
                "case_ref": item.case_ref,
                "case_description": item.case_description,
                "message": item.message,
            }
            writer.writerow({key: _csv_cell(value) for key, value in record.items()})
