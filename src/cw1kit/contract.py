"""Validate external Annex D files without consulting CargoWise internals (R6, R7)."""

from __future__ import annotations

import csv
import json
import math
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol, cast

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode


@dataclass(frozen=True, slots=True)
class Finding:
    """One actionable, payload-redacted observation (R7-AC3)."""

    path: str
    line: int | None
    rule: str
    message: str
    severity: Literal["error", "warning"]


class EventLike(Protocol):
    """The model.Event serialization boundary (R7-AC1)."""

    def to_dict(self) -> dict[str, object]:
        """Return schema properties as JSON-compatible values (R7-AC1)."""
        ...


def _reject_constant(value: str) -> object:
    raise ValueError("Non-finite JSON numbers are refused.")


def _finite_float(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON numbers are refused.")
    return number


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON member names are refused.")
        result[key] = value
    return result


def _json(text: str) -> object:
    return cast(
        object,
        json.loads(
            text,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
            object_pairs_hook=_unique_object,
        ),
    )


def _pointer(parts: tuple[str | int, ...]) -> str:
    return "/" + "/".join(str(p).replace("~", "~0").replace("/", "~1") for p in parts)


def _references(value: object) -> Iterator[str]:
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {"$ref", "$dynamicRef"} and isinstance(child, str):
                yield child
            yield from _references(child)
    elif isinstance(value, list):
        for child in value:
            yield from _references(child)


def validate_events(path: Path, schema_path: Path) -> list[Finding]:
    """Check JSONL, schema, immutable IDs and payloads (R6-AC2/3, R7-AC3/4/6).

    Lines are one-based physical lines, including blank lines. The schema must be
    self-contained Draft 2020-12; external references are refused before validation.
    Identical decoded objects are redeliveries, regardless of key order/whitespace.
    Findings never copy rejected field values into logs.
    """
    try:
        schema = _json(schema_path.read_text(encoding="utf-8-sig"))
        if not isinstance(schema, dict):
            raise ValueError("An object schema is required.")
        if schema.get("$schema", "https://json-schema.org/draft/2020-12/schema") != (
            "https://json-schema.org/draft/2020-12/schema"
        ):
            raise ValueError("A Draft 2020-12 schema is required.")
        if any(not ref.startswith("#") for ref in _references(schema)):
            return [
                Finding(
                    str(schema_path),
                    None,
                    "schema.external_reference",
                    "External schema references are refused; validation is offline.",
                    "error",
                )
            ]
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
    except (OSError, UnicodeError, ValueError, RecursionError, SchemaError):
        return [
            Finding(
                str(schema_path),
                None,
                "schema.invalid",
                "The schema cannot be read or is invalid.",
                "error",
            )
        ]

    findings: list[Finding] = []
    seen: dict[str, tuple[str, int]] = {}
    try:
        with path.open(encoding="utf-8-sig") as source:
            for line, raw in enumerate(source, 1):
                try:
                    event = _json(raw)
                except (ValueError, RecursionError):
                    findings.append(
                        Finding(
                            str(path),
                            line,
                            "json.invalid",
                            "A strict JSON object is required on this line.",
                            "error",
                        )
                    )
                    continue
                if not isinstance(event, dict):
                    findings.append(
                        Finding(
                            str(path), line, "json.object", "The event must be an object.", "error"
                        )
                    )
                    continue
                try:
                    errors = list(validator.iter_errors(event))
                except Exception:
                    # Invalid local references fail closed instead of aborting the caller.
                    findings.append(
                        Finding(
                            str(schema_path),
                            None,
                            "schema.evaluation",
                            "The schema cannot be evaluated; check its local references.",
                            "error",
                        )
                    )
                    return findings
                for error in errors:
                    location = _pointer(tuple(error.absolute_path))
                    findings.append(
                        Finding(
                            str(path),
                            line,
                            f"schema.{error.validator}",
                            f"{location}: the event violates the schema constraint.",
                            "error",
                        )
                    )
                timestamp = event.get("occurred_at")
                if isinstance(timestamp, str):
                    try:
                        datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                    except ValueError:
                        findings.append(
                            Finding(
                                str(path),
                                line,
                                "event.calendar_time",
                                "/occurred_at: a real calendar time is required.",
                                "error",
                            )
                        )
                for finding in guard_payload(event):
                    findings.append(
                        replace(
                            finding,
                            path=str(path),
                            line=line,
                            message=f"{finding.path}: {finding.message}",
                        )
                    )
                event_id = event.get("event_id")
                if isinstance(event_id, str) and event_id:
                    canonical = json.dumps(
                        event,
                        sort_keys=True,
                        separators=(",", ":"),
                        ensure_ascii=False,
                        allow_nan=False,
                    )
                    if event_id in seen:
                        original, first_line = seen[event_id]
                        identical = original == canonical
                        findings.append(
                            Finding(
                                str(path),
                                line,
                                "event.redelivery" if identical else "event.id_conflict",
                                f"This event ID first occurred on line {first_line}; "
                                + (
                                    "the content is identical."
                                    if identical
                                    else "the content differs."
                                ),
                                "warning" if identical else "error",
                            )
                        )
                    else:
                        seen[event_id] = (canonical, line)
    except (OSError, UnicodeError):
        findings.append(
            Finding(
                str(path), None, "io.read", "The event file cannot be read completely.", "error"
            )
        )
    return findings


def _leaves(
    value: object, parts: tuple[str | int, ...] = ()
) -> Iterator[tuple[tuple[str | int, ...], object]]:
    if isinstance(value, Mapping):
        for key, child in value.items():
            yield from _leaves(child, (*parts, str(key)))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            yield from _leaves(child, (*parts, index))
    else:
        yield parts, value


def _probable_name(text: str) -> bool:
    prefix, _, body = text.partition(":")
    candidate = body if prefix in {"role", "svc", "agent"} else text
    words = [part for part in re.split(r"[\s._:-]+", candidate) if part]
    title_words = [w for w in words if w.isalpha() and w[0].isupper() and w[1:].islower()]
    if len(words) in {2, 3} and len(title_words) == len(words):
        return True
    return bool(
        prefix not in {"svc", "agent"} and re.fullmatch(r"[a-z]{2,}[._][a-z]{2,}", candidate)
    )


def guard_payload(event: Mapping[str, object] | EventLike) -> list[Finding]:
    """Detect likely sensitive content in text, including nested text (R7-AC3, A-09).

    This heuristic supplements the allowlist schema; it is not a privacy proof.
    Probable names require review and are reported as errors. Opaque identifiers
    may produce false positives; values are never included in the findings.
    """
    data = event if isinstance(event, Mapping) else event.to_dict()
    findings: list[Finding] = []
    currency = re.compile(
        r"(?i)(?<![A-Z])(?:USD|EUR|CHF|GBP|JPY|CNY|AUD|CAD|NZD|SGD|HKD|AED|INR|BRL|ZAR|SEK|NOK|DKK|PLN)(?![A-Z])|[$€£¥]"
    )
    email = re.compile(r"[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
    iban = re.compile(r"\b[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]){11,30}\b", re.I)
    phone = re.compile(r"(?<![\w])\+?\d(?:[ ()-]*\d){8,14}(?![\w])")
    amount = re.compile(r"(?<![\w])[-+]?\d[\d'’ ,]*[.,]\d{2}(?![\w])")
    for parts, value in _leaves(data):
        key = str(parts[-1]) if parts else ""
        rules: set[str] = set()
        if key.lower() in {
            "amount",
            "buy_amount",
            "sell_amount",
            "price",
            "invoice_total",
            "currency",
        }:
            rules.add("commercial_value")
        if isinstance(value, str):
            uuid_field = key in {"event_id", "overrides_event_id", "corrects_event_id"}
            if uuid_field and re.fullmatch(
                r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value
            ):
                continue
            if key == "occurred_at" and re.fullmatch(
                r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z", value
            ):
                continue
            if email.search(value):
                rules.add("email")
            if currency.search(value):
                rules.add("currency")
            if iban.search(value):
                rules.add("iban")
            if phone.search(value):
                rules.add("phone")
            if amount.search(value):
                rules.add("amount")
            if key in {"actor_id", "job_key", "correlation_id"} and _probable_name(value):
                rules.add("probable_person_name")
        for rule in sorted(rules):
            findings.append(
                Finding(
                    _pointer(parts),
                    None,
                    f"payload.{rule}",
                    f"Potential {rule.replace('_', ' ')} content is refused on the default grant.",
                    "error",
                )
            )
    return findings


def _yaml_tree(path: Path) -> tuple[Node | None, list[Finding]]:
    try:
        tree = yaml.compose(path.read_text(encoding="utf-8-sig"), Loader=yaml.SafeLoader)
    except (OSError, UnicodeError, yaml.YAMLError):
        return None, [
            Finding(
                str(path), None, "yaml.invalid", "The YAML file cannot be read or parsed.", "error"
            )
        ]
    if tree is None:
        return None, [
            Finding(str(path), None, "yaml.empty", "A YAML mapping is required.", "error")
        ]
    findings: list[Finding] = []
    visited: set[int] = set()

    def visit(node: Node) -> None:
        if id(node) in visited:
            findings.append(
                Finding(
                    str(path),
                    node.start_mark.line + 1,
                    "yaml.alias",
                    "YAML aliases are refused in governance files.",
                    "error",
                )
            )
            return
        visited.add(id(node))
        if isinstance(node, MappingNode):
            keys: set[str] = set()
            for key, value in node.value:
                if not isinstance(key, ScalarNode):
                    findings.append(
                        Finding(
                            str(path),
                            key.start_mark.line + 1,
                            "yaml.key",
                            "Scalar mapping keys are required.",
                            "error",
                        )
                    )
                elif key.value in keys:
                    findings.append(
                        Finding(
                            str(path),
                            key.start_mark.line + 1,
                            "yaml.duplicate_key",
                            "A governance key occurs more than once.",
                            "error",
                        )
                    )
                else:
                    keys.add(key.value)
                visit(value)
        elif isinstance(node, SequenceNode):
            for child in node.value:
                visit(child)

    visit(tree)
    return tree, findings


def _mapping(node: Node) -> dict[str, Node]:
    if not isinstance(node, MappingNode):
        return {}
    return {key.value: value for key, value in node.value if isinstance(key, ScalarNode)}


def validate_reason_mapping(path: Path, families_path: Path) -> list[Finding]:
    """Check a version ledger of customer codes and labels (R6-AC3, R7-AC4).

    Historical versions must remain in the input ledger. One overwritten snapshot
    cannot prove that a historical label was preserved. Both labels and families
    are immutable within (reason_set_version, customer_code).
    """
    tree, findings = _yaml_tree(families_path)
    families: set[str] = set()
    family_nodes = _mapping(tree).get("families") if tree is not None else None
    if not isinstance(family_nodes, SequenceNode):
        findings.append(
            Finding(
                str(families_path),
                None,
                "reason.families",
                "A families sequence is required.",
                "error",
            )
        )
        return findings
    for node in family_nodes.value:
        code = _mapping(node).get("code")
        if not isinstance(code, ScalarNode) or not code.value or code.value in families:
            findings.append(
                Finding(
                    str(families_path),
                    node.start_mark.line + 1,
                    "reason.family_code",
                    "Every family needs one distinct nonempty code.",
                    "error",
                )
            )
        else:
            families.add(code.value)
    seen: dict[tuple[str, str], tuple[str, str]] = {}
    required = {"customer_code", "customer_label", "reason_family", "reason_set_version"}
    try:
        with path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.reader(source, strict=True)
            header = next(reader, [])
            if not required <= set(header) or len(header) != len(set(header)):
                return [
                    *findings,
                    Finding(
                        str(path),
                        1,
                        "reason.header",
                        "The mapping requires distinct code, label, family and version columns.",
                        "error",
                    ),
                ]
            while True:
                line = reader.line_num + 1
                row = next(reader, None)
                if row is None:
                    break
                if len(row) != len(header):
                    findings.append(
                        Finding(
                            str(path),
                            line,
                            "reason.row",
                            "The number of cells differs from the header.",
                            "error",
                        )
                    )
                    continue
                record = dict(zip(header, row, strict=True))
                if any(
                    not record[key].strip() or record[key] != record[key].strip()
                    for key in required
                ):
                    findings.append(
                        Finding(
                            str(path),
                            line,
                            "reason.empty_or_padded",
                            "Required cells must be nonempty and unpadded.",
                            "error",
                        )
                    )
                family = record["reason_family"]
                if family not in families:
                    findings.append(
                        Finding(
                            str(path),
                            line,
                            "reason.unknown_family",
                            "The reason family is not in the canonical family set.",
                            "error",
                        )
                    )
                identity = record["reason_set_version"], record["customer_code"]
                meaning = record["customer_label"], family
                if identity in seen:
                    rule = (
                        "reason.duplicate"
                        if seen[identity] == meaning
                        else "reason.version_required"
                    )
                    findings.append(
                        Finding(
                            str(path),
                            line,
                            rule,
                            "A code must occur once per version. "
                            "A label or family change requires a new version.",
                            "error",
                        )
                    )
                else:
                    seen[identity] = meaning
            if not seen:
                findings.append(
                    Finding(
                        str(path),
                        None,
                        "reason.empty",
                        "At least one reason mapping is required.",
                        "error",
                    )
                )
    except (OSError, UnicodeError, csv.Error):
        findings.append(
            Finding(
                str(path),
                None,
                "reason.read",
                "The reason mapping cannot be read completely.",
                "error",
            )
        )
    return findings


def lint_charter(path: Path) -> list[Finding]:
    """Report every OPEN token and conflicting current versions (R3-AC5, R6).

    OPEN in comments also remains visible. Version domains stay separate: charter,
    contract/schema, measure definition and reason set are not interchangeable.
    The linter checks declarations, not signatures or an absent change history.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return [Finding(str(path), None, "charter.read", "The charter cannot be read.", "error")]
    findings = [
        Finding(
            str(path),
            text.count("\n", 0, match.start()) + 1,
            "charter.open",
            "An OPEN token remains to be agreed.",
            "warning",
        )
        for match in re.finditer(r"\bOPEN\b", text)
    ]
    tree, yaml_findings = _yaml_tree(path)
    findings.extend(yaml_findings)
    versions: dict[str, tuple[str, int]] = {}
    visited: set[int] = set()
    aliases = {
        "schema": "contract",
        "definition": "measure",
        "measure_definition": "measure",
        "reason_set": "reason",
    }

    def record(domain: str, value: str, line: int) -> None:
        if value == "OPEN":
            return
        domain = aliases.get(domain, domain)
        if domain in versions and versions[domain][0] != value:
            findings.append(
                Finding(
                    str(path),
                    line,
                    "charter.version_conflict",
                    f"The {domain} version differs from its declaration "
                    f"on line {versions[domain][1]}.",
                    "error",
                )
            )
        else:
            versions[domain] = value, line

    def visit(node: Node, trail: tuple[str, ...] = ()) -> None:
        if id(node) in visited:
            return
        visited.add(id(node))
        if isinstance(node, MappingNode):
            for key, child in node.value:
                name = key.value if isinstance(key, ScalarNode) else ""
                if name.endswith("_version") and isinstance(child, ScalarNode):
                    record(name.removesuffix("_version"), child.value, child.start_mark.line + 1)
                elif name == "version" and isinstance(child, ScalarNode):
                    record(
                        trail[-1] if trail else "charter", child.value, child.start_mark.line + 1
                    )
                visit(child, (*trail, name))
        elif isinstance(node, SequenceNode):
            for child in node.value:
                visit(child, trail)
        elif isinstance(node, ScalarNode):
            for match in re.finditer(
                r"\b(contract|schema|definition|measure|reason_set|charter)"
                r"[ _-]+version\s*[:=]?\s+([A-Za-z0-9][A-Za-z0-9._-]*)",
                node.value,
                re.I,
            ):
                record(match[1].lower(), match[2].rstrip("."), node.start_mark.line + 1)

    if tree is not None:
        if not isinstance(tree, MappingNode):
            findings.append(
                Finding(str(path), 1, "charter.mapping", "The charter must be a mapping.", "error")
            )
        visit(tree)
    return sorted(findings, key=lambda finding: (finding.line or 0, finding.rule))
