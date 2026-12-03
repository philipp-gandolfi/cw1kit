"""Compatibility cases for the real step-event schema and for small edited copies (R7-AC6)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from cw1kit.compat import check_version, compare_schemas, required_bump

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_FILE = ROOT / "contract" / "step-event.schema.json"
EVENTS_FILE = ROOT / "tests" / "golden" / "events.jsonl"
SCHEMA_PATH = SCHEMA_FILE


def _schema() -> dict[str, Any]:
    loaded = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _apply(mutator: Any) -> Any:
    schema = _schema()
    edited = copy.deepcopy(schema)
    mutator(edited)
    before = json.dumps(schema, sort_keys=True)
    report = compare_schemas(schema, edited)
    assert json.dumps(schema, sort_keys=True) == before
    return report


def test_real_schema_against_itself_requires_nothing() -> None:
    schema = _schema()
    report = compare_schemas(schema, copy.deepcopy(schema))
    assert report.changes == ()
    assert report.backward == "compatible"
    assert report.forward == "compatible"
    assert report.full == "compatible"
    assert required_bump(report) == "none"
    assert "No version bump" in report.summary()
    verdict = check_version("0.1.0", "0.1.0", report)
    assert verdict.ok is True
    assert verdict.actual == "none"


def test_reordering_the_real_schema_is_not_a_change() -> None:
    schema = _schema()
    edited = copy.deepcopy(schema)
    edited["required"] = list(reversed(schema["required"]))
    edited["properties"] = {
        key: schema["properties"][key] for key in reversed(list(schema["properties"]))
    }
    edited["properties"]["event_type"] = copy.deepcopy(schema["properties"]["event_type"])
    edited["properties"]["event_type"]["enum"] = list(
        reversed(schema["properties"]["event_type"]["enum"])
    )
    edited["allOf"] = list(reversed(schema["allOf"]))
    report = compare_schemas(schema, edited)
    assert report.changes == ()
    assert required_bump(report) == "none"


def _description(schema: dict[str, Any]) -> None:
    schema["description"] = "MODEL annotation only."


def _title(schema: dict[str, Any]) -> None:
    schema["title"] = "MODEL title"


def _id_label(schema: dict[str, Any]) -> None:
    schema["$id"] = "urn:kinward:proposal:cw1:step-event:0.1.1"


def _version_const(schema: dict[str, Any]) -> None:
    schema["properties"]["schema_version"]["const"] = "0.2.0"


def _add_optional(schema: dict[str, Any]) -> None:
    schema["properties"]["model_note"] = {"type": "string", "minLength": 1, "maxLength": 16}


def _add_required(schema: dict[str, Any]) -> None:
    schema["properties"]["model_ticket"] = {"type": "string"}
    schema["required"].append("model_ticket")


def _remove_optional(schema: dict[str, Any]) -> None:
    del schema["properties"]["source_lane"]


def _remove_required_property(schema: dict[str, Any]) -> None:
    del schema["properties"]["event_id"]
    schema["required"] = [name for name in schema["required"] if name != "event_id"]


def _unrequire_event_id(schema: dict[str, Any]) -> None:
    schema["required"] = [name for name in schema["required"] if name != "event_id"]


def _require_source_lane(schema: dict[str, Any]) -> None:
    schema["required"].append("source_lane")


def _enum_add(schema: dict[str, Any]) -> None:
    schema["properties"]["product_class"]["enum"].append("model_extra")


def _enum_remove(schema: dict[str, Any]) -> None:
    schema["properties"]["product_class"]["enum"].remove("project")


def _pattern_replace(schema: dict[str, Any]) -> None:
    schema["properties"]["job_key"]["pattern"] = "^MODEL-[A-Z0-9]{1,8}$"


def _min_length(schema: dict[str, Any]) -> None:
    schema["properties"]["company_code"]["minLength"] = 4


def _max_length_tighten(schema: dict[str, Any]) -> None:
    schema["properties"]["company_code"]["maxLength"] = 8


def _allow_extra_fields(schema: dict[str, Any]) -> None:
    schema["additionalProperties"] = True


def _dependent_add(schema: dict[str, Any]) -> None:
    schema["dependentRequired"]["correlation_id"] = ["evidence_reference"]


def _dependent_remove(schema: dict[str, Any]) -> None:
    schema["dependentRequired"]["reason_code"] = ["reason_set_version"]


def _conditional_add(schema: dict[str, Any]) -> None:
    schema["allOf"].append(
        {
            "if": {
                "properties": {
                    "event_type": {"const": "step.completed"},
                    "actor_type": {"const": "agent"},
                }
            },
            "then": {"required": ["correlation_id"]},
        }
    )


def _conditional_remove(schema: dict[str, Any]) -> None:
    schema["allOf"] = [
        branch
        for branch in schema["allOf"]
        if branch["if"]["properties"]["event_type"]["const"] != "step.evidence"
    ]


def _drop_human_reason(schema: dict[str, Any]) -> None:
    for branch in schema["allOf"]:
        properties = branch["if"]["properties"]
        if properties.get("event_type", {}).get("const") == "step.completed":
            branch["then"]["required"] = []


def _actor_const(schema: dict[str, Any]) -> None:
    for branch in schema["allOf"]:
        if branch["if"]["properties"]["event_type"]["const"] == "step.applicable":
            branch["then"]["properties"]["actor_type"]["const"] = "agent"


def _widen_type(schema: dict[str, Any]) -> None:
    schema["properties"]["applicable"]["type"] = ["boolean", "null"]


def _format_keyword(schema: dict[str, Any]) -> None:
    schema["properties"]["job_key"]["format"] = "idn-hostname"


def _dialect(schema: dict[str, Any]) -> None:
    schema["$schema"] = "https://json-schema.org/draft-07/schema"


@pytest.mark.parametrize(
    ("name", "mutator", "bump", "backward", "forward", "kind", "uncertain"),
    [
        ("description", _description, "patch", "compatible", "compatible", "annotation", False),
        ("title", _title, "patch", "compatible", "compatible", "annotation", False),
        ("id-label", _id_label, "patch", "compatible", "compatible", "annotation", False),
        (
            "version-const",
            _version_const,
            "patch",
            "compatible",
            "compatible",
            "version_marker",
            False,
        ),
        ("add-optional", _add_optional, "major", "compatible", "breaking", "property_added", False),
        ("add-required", _add_required, "major", "breaking", "breaking", "property_added", False),
        (
            "remove-optional",
            _remove_optional,
            "major",
            "breaking",
            "compatible",
            "property_removed",
            False,
        ),
        (
            "remove-required-property",
            _remove_required_property,
            "major",
            "breaking",
            "breaking",
            "property_removed",
            False,
        ),
        (
            "unrequire",
            _unrequire_event_id,
            "major",
            "compatible",
            "breaking",
            "required_removed",
            False,
        ),
        (
            "require-existing",
            _require_source_lane,
            "major",
            "breaking",
            "compatible",
            "required_added",
            False,
        ),
        ("enum-add", _enum_add, "major", "compatible", "breaking", "enum_changed", False),
        ("enum-remove", _enum_remove, "major", "breaking", "compatible", "enum_changed", False),
        (
            "pattern-replace",
            _pattern_replace,
            "major",
            "breaking",
            "breaking",
            "pattern_changed",
            True,
        ),
        ("min-length", _min_length, "major", "breaking", "compatible", "bound_changed", False),
        (
            "max-length",
            _max_length_tighten,
            "major",
            "breaking",
            "compatible",
            "bound_changed",
            False,
        ),
        (
            "additional-properties",
            _allow_extra_fields,
            "major",
            "compatible",
            "breaking",
            "additional_properties_changed",
            False,
        ),
        (
            "dependent-add",
            _dependent_add,
            "major",
            "breaking",
            "compatible",
            "dependent_required_changed",
            False,
        ),
        (
            "dependent-remove",
            _dependent_remove,
            "major",
            "compatible",
            "breaking",
            "dependent_required_changed",
            False,
        ),
        (
            "conditional-add",
            _conditional_add,
            "major",
            "breaking",
            "breaking",
            "conditional_added",
            True,
        ),
        (
            "conditional-remove",
            _conditional_remove,
            "major",
            "breaking",
            "breaking",
            "conditional_removed",
            True,
        ),
        (
            "human-reason-optional",
            _drop_human_reason,
            "major",
            "compatible",
            "breaking",
            "required_removed",
            False,
        ),
        ("actor-const", _actor_const, "major", "breaking", "breaking", "const_changed", False),
        ("widen-type", _widen_type, "major", "compatible", "breaking", "type_changed", False),
        ("format-keyword", _format_keyword, "major", "breaking", "breaking", "unclassified", True),
        ("dialect", _dialect, "major", "breaking", "breaking", "dialect_changed", True),
    ],
)
def test_real_schema_edits(
    name: str,
    mutator: Any,
    bump: str,
    backward: str,
    forward: str,
    kind: str,
    uncertain: bool,
) -> None:
    report = _apply(mutator)
    assert name
    assert required_bump(report) == bump
    assert report.backward == backward
    assert report.forward == forward
    assert [change.kind for change in report.changes] == [kind]
    assert report.changes[0].uncertain is uncertain
    if uncertain:
        assert report.uncertain
    full = "compatible" if backward == "compatible" and forward == "compatible" else "breaking"
    assert report.full == full


def test_loosening_max_length_is_a_major_bump_for_strict_subscribers() -> None:
    old = _schema()
    new = copy.deepcopy(old)
    old["properties"]["company_code"]["maxLength"] = 8
    new["properties"]["company_code"]["maxLength"] = 32
    report = compare_schemas(old, new)
    assert required_bump(report) == "major"
    assert report.backward == "compatible"
    assert report.forward == "breaking"
    assert report.changes[0].kind == "bound_changed"


def test_narrowing_a_type_is_major() -> None:
    old = _schema()
    new = copy.deepcopy(old)
    old["properties"]["applicable"]["type"] = ["boolean", "null"]
    new["properties"]["applicable"]["type"] = "boolean"
    report = compare_schemas(old, new)
    assert required_bump(report) == "major"
    assert report.backward == "breaking"
    assert report.forward == "compatible"


def test_pattern_added_and_removed() -> None:
    old = _schema()
    new = copy.deepcopy(old)
    del new["properties"]["job_key"]["pattern"]
    removed = compare_schemas(old, new)
    assert removed.changes[0].kind == "pattern_changed"
    assert removed.changes[0].uncertain is False
    assert required_bump(removed) == "major"
    added = compare_schemas(new, old)
    assert required_bump(added) == "major"
    assert added.backward == "breaking"


def test_fully_compatible_optional_property_is_minor() -> None:
    old: dict[str, Any] = {
        "type": "object",
        "additionalProperties": True,
        "properties": {"kept": {"type": "string"}},
    }
    new = copy.deepcopy(old)
    new["properties"]["model_extra"] = {"type": "string"}
    report = compare_schemas(old, new)
    assert report.full == "compatible"
    assert required_bump(report) == "minor"
    assert report.changes[0].kind == "property_added"


def test_version_gate_covers_a_major_break_only_with_a_major_bump() -> None:
    report = _apply(_enum_remove)
    assert required_bump(report) == "major"
    assert check_version("0.1.0", "1.0.0", report).ok is True
    refused = check_version("0.1.0", "0.2.0", report)
    assert refused.ok is False
    assert refused.actual == "minor"
    assert "require a major bump" in refused.summary
    same = check_version("0.1.0", "0.1.0", report)
    assert same.ok is False
    assert same.actual == "none"


def test_version_gate_accepts_a_larger_bump_and_refuses_a_downgrade() -> None:
    report = _apply(_add_optional)
    assert required_bump(report) == "major"
    assert check_version("0.1.0", "1.0.0", report).ok is True
    assert check_version("0.1.0", "0.2.0", report).ok is False
    assert check_version("0.1.0", "0.1.1", report).ok is False
    downgrade = check_version("0.2.0", "0.1.9", report)
    assert downgrade.ok is False
    assert downgrade.actual == "downgrade"
    assert "backwards" in downgrade.summary


def test_version_gate_rejects_a_version_that_is_not_three_numbers() -> None:
    report = compare_schemas(_schema(), _schema())
    for old, new in (("0.1", "0.2.0"), ("v0.1.0", "0.2.0"), ("01.2.3", "1.2.3")):
        verdict = check_version(old, new, report)
        assert verdict.ok is False
        assert verdict.actual == "invalid"


def test_patch_marker_can_stay_on_a_patch_bump() -> None:
    report = _apply(_version_const)
    assert check_version("0.1.0", "0.1.1", report).ok is True
    assert check_version("0.1.0", "0.1.0", report).ok is False


def test_forward_break_is_major_under_decision_p09() -> None:
    """P-09: subscribers validate with additionalProperties false, so a new field is major."""
    report = _apply(_add_optional)
    assert report.backward == "compatible"
    assert report.forward == "breaking"
    assert required_bump(report) == "major"
