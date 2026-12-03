"""Compatibility of two step-event schemas (R7-AC6).

Modes follow a schema registry:

* BACKWARD: documents written with the old schema still validate against the new one.
* FORWARD: documents written with the new schema still validate against the old one.
* FULL: both directions.

A difference that cannot be classified safely is reported as breaking in both
directions, with the reason on the change. ``schema_version`` is the version
label, not a validation rule: a change of its ``const`` is a patch marker, and
``check_version`` is the gate that demands the bump.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, cast

Bump = Literal["major", "minor", "patch", "none"]
ActualBump = Literal["major", "minor", "patch", "none", "downgrade", "invalid"]
Direction = Literal["compatible", "breaking"]

_ANNOTATIONS = frozenset(
    {
        "$comment",
        "$id",
        "default",
        "deprecated",
        "description",
        "examples",
        "readOnly",
        "title",
        "writeOnly",
    }
)
_LOWER_BOUNDS = frozenset({"exclusiveMinimum", "minItems", "minLength", "minProperties", "minimum"})
_UPPER_BOUNDS = frozenset({"exclusiveMaximum", "maxItems", "maxLength", "maxProperties", "maximum"})
_HANDLED = (
    _ANNOTATIONS
    | _LOWER_BOUNDS
    | _UPPER_BOUNDS
    | frozenset(
        {
            "$schema",
            "additionalProperties",
            "allOf",
            "const",
            "dependentRequired",
            "enum",
            "pattern",
            "properties",
            "required",
            "type",
        }
    )
)
_RANK: dict[str, int] = {"none": 0, "patch": 1, "minor": 2, "major": 3}
_SURFACE = frozenset({"property_added", "property_removed"})


@dataclass(frozen=True, slots=True)
class Change:
    """One difference between two schemas."""

    path: str
    kind: str
    detail: str
    backward_ok: bool
    forward_ok: bool
    uncertain: bool
    reason: str

    @property
    def backward(self) -> Direction:
        """BACKWARD result for this change."""
        return "compatible" if self.backward_ok else "breaking"

    @property
    def forward(self) -> Direction:
        """FORWARD result for this change."""
        return "compatible" if self.forward_ok else "breaking"


@dataclass(frozen=True, slots=True)
class CompatReport:
    """Every classified difference, plus the three registry modes (R7-AC6)."""

    changes: tuple[Change, ...]

    @property
    def backward(self) -> Direction:
        """BACKWARD for the whole schema."""
        return "compatible" if all(change.backward_ok for change in self.changes) else "breaking"

    @property
    def forward(self) -> Direction:
        """FORWARD for the whole schema."""
        return "compatible" if all(change.forward_ok for change in self.changes) else "breaking"

    @property
    def full(self) -> Direction:
        """FULL: compatible only when both directions are compatible."""
        if self.backward == "compatible" and self.forward == "compatible":
            return "compatible"
        return "breaking"

    @property
    def uncertain(self) -> tuple[Change, ...]:
        """Changes that were treated as breaking because they are not decidable here."""
        return tuple(change for change in self.changes if change.uncertain)

    def summary(self) -> str:
        """One English sentence a person can read without the change list."""
        if not self.changes:
            return "The schemas accept the same documents. No version bump is required."
        count = len(self.changes)
        noun = "change" if count == 1 else "changes"
        return (
            f"{count} {noun}. Backward is {self.backward}. "
            f"Forward is {self.forward}. Full is {self.full}."
        )


@dataclass(frozen=True, slots=True)
class Verdict:
    """Whether the declared version bump covers the schema difference (R7-AC6)."""

    ok: bool
    required: Bump
    actual: ActualBump
    summary: str


def compare_schemas(old: Mapping[str, Any], new: Mapping[str, Any]) -> CompatReport:
    """Classify every difference between two JSON Schemas.

    Producers and consumers are scored separately, in the BACKWARD, FORWARD and
    FULL modes used by a schema registry (R7-AC6). The inputs are not modified.
    """
    changes = _diff(old, new, "")
    ordered = tuple(sorted(changes, key=lambda change: (change.path, change.kind, change.detail)))
    return CompatReport(ordered)


def required_bump(report: CompatReport) -> Bump:
    """Semver bump the contract must take (R7-AC6).

    * major: not backward compatible or not forward compatible, including any change
      that could not be classified safely. Subscribers of this contract validate with
      ``additionalProperties: false``, so a change that can break an existing
      subscriber is a new major version (decision P-09, Nov. 27, 2026).
    * minor: fully compatible, and a property was added or removed.
    * patch: annotations only, including the ``schema_version`` label.
    * none: no difference.
    """
    if any(not change.backward_ok for change in report.changes):
        return "major"
    if any(not change.forward_ok for change in report.changes):
        return "major"
    if any(change.kind in _SURFACE for change in report.changes):
        return "minor"
    if report.changes:
        return "patch"
    return "none"


def check_version(old_version: str, new_version: str, report: CompatReport) -> Verdict:
    """Accept the version pair only when the bump covers ``required_bump`` (R7-AC6).

    A larger bump is accepted. An equal version is accepted only when no bump
    is required. A lower version is never accepted.
    """
    required = required_bump(report)
    old_parts = _parse_version(old_version)
    new_parts = _parse_version(new_version)
    if old_parts is None or new_parts is None:
        return Verdict(
            ok=False,
            required=required,
            actual="invalid",
            summary=(
                f"Version {old_version!r} to {new_version!r} is not a three-part "
                "contract version, so it cannot cover the schema change."
            ),
        )
    actual = _actual_bump(old_parts, new_parts)
    if actual == "downgrade":
        return Verdict(
            ok=False,
            required=required,
            actual=actual,
            summary=(
                f"Version {new_version} is lower than {old_version}. "
                "A contract version does not go backwards."
            ),
        )
    if _RANK[actual] >= _RANK[required]:
        return Verdict(
            ok=True,
            required=required,
            actual=actual,
            summary=(
                f"Version {old_version} to {new_version} is a {actual} bump, "
                f"which covers the required {required} bump."
            ),
        )
    return Verdict(
        ok=False,
        required=required,
        actual=actual,
        summary=(
            f"Version {old_version} to {new_version} is a {actual} bump, "
            f"but the schema changes require a {required} bump."
        ),
    )


def _diff(old: Any, new: Any, path: str) -> list[Change]:
    if old == new:
        return []
    if not isinstance(old, dict) or not isinstance(new, dict):
        return [_uncertain(path or "/", "value_changed", "The schema node changed shape.")]
    old_map = cast(Mapping[str, Any], old)
    new_map = cast(Mapping[str, Any], new)
    changes: list[Change] = []
    changes.extend(_diff_annotations(old_map, new_map, path))
    changes.extend(_diff_dialect(old_map, new_map, path))
    changes.extend(_diff_additional(old_map, new_map, path))
    changes.extend(_diff_properties(old_map, new_map, path))
    changes.extend(_diff_required(old_map, new_map, path))
    changes.extend(_diff_type(old_map, new_map, path))
    changes.extend(_diff_enum(old_map, new_map, path))
    changes.extend(_diff_const(old_map, new_map, path))
    changes.extend(_diff_pattern(old_map, new_map, path))
    changes.extend(_diff_bounds(old_map, new_map, path))
    changes.extend(_diff_dependent_required(old_map, new_map, path))
    changes.extend(_diff_all_of(old_map, new_map, path))
    changes.extend(_diff_leftovers(old_map, new_map, path))
    return changes


def _diff_annotations(old: Mapping[str, Any], new: Mapping[str, Any], path: str) -> list[Change]:
    changes: list[Change] = []
    for key in sorted(_ANNOTATIONS):
        if old.get(key) == new.get(key):
            continue
        if key not in old and key not in new:
            continue
        where = _join(path, key)
        changes.append(
            _change(
                where,
                "annotation",
                f"Annotation {key} changed.",
                backward_ok=True,
                forward_ok=True,
                uncertain=False,
                reason="Annotations do not change which documents validate.",
            )
        )
    return changes


def _diff_dialect(old: Mapping[str, Any], new: Mapping[str, Any], path: str) -> list[Change]:
    if old.get("$schema") == new.get("$schema"):
        return []
    return [
        _uncertain(
            _join(path, "$schema"),
            "dialect_changed",
            "The JSON Schema dialect changed, so the keywords are not compared.",
        )
    ]


def _additional(schema: Mapping[str, Any]) -> bool | None:
    if "additionalProperties" not in schema:
        return True
    value = schema["additionalProperties"]
    if isinstance(value, bool):
        return value
    return None


def _diff_additional(old: Mapping[str, Any], new: Mapping[str, Any], path: str) -> list[Change]:
    old_flag = _additional(old)
    new_flag = _additional(new)
    if old_flag == new_flag and old_flag is not None:
        return []
    if old_flag is None or new_flag is None:
        if old.get("additionalProperties") == new.get("additionalProperties"):
            return []
        return [
            _uncertain(
                _join(path, "additionalProperties"),
                "additional_properties_changed",
                "additionalProperties is a schema, not a boolean, so it is not classified.",
            )
        ]
    where = _join(path, "additionalProperties")
    if old_flag is True and new_flag is False:
        return [
            _change(
                where,
                "additional_properties_changed",
                "additionalProperties changed from allowing extra fields to refusing them.",
                backward_ok=False,
                forward_ok=True,
                uncertain=False,
                reason=(
                    "An old document may carry an extra field the new schema refuses. "
                    "A new document has no extra field, so the old schema still accepts it."
                ),
            )
        ]
    return [
        _change(
            where,
            "additional_properties_changed",
            "additionalProperties changed from refusing extra fields to allowing them.",
            backward_ok=True,
            forward_ok=False,
            uncertain=False,
            reason=(
                "Old documents were produced without extra fields, so the new schema accepts them. "
                "A new document may carry an extra field the old schema refuses."
            ),
        )
    ]


def _diff_properties(old: Mapping[str, Any], new: Mapping[str, Any], path: str) -> list[Change]:
    if "properties" not in old and "properties" not in new:
        return []
    old_props = old.get("properties", {})
    new_props = new.get("properties", {})
    if not isinstance(old_props, dict) or not isinstance(new_props, dict):
        return [
            _uncertain(
                _join(path, "properties"), "properties_changed", "properties is not an object."
            )
        ]
    old_required = _required_set(old)
    new_required = _required_set(new)
    old_extra = _additional(old)
    new_extra = _additional(new)
    changes: list[Change] = []
    for name in sorted(set(old_props) - set(new_props)):
        changes.append(_property_removed(path, name, old_required, new_extra))
    for name in sorted(set(new_props) - set(old_props)):
        changes.append(_property_added(path, name, new_required, old_extra))
    for name in sorted(set(old_props) & set(new_props)):
        changes.extend(_diff(old_props[name], new_props[name], _join(path, "properties", name)))
    return changes


def _property_removed(
    path: str,
    name: str,
    old_required: set[str] | None,
    new_extra: bool | None,
) -> Change:
    where = _join(path, "properties", name)
    if new_extra is None or old_required is None:
        return _uncertain(
            where,
            "property_removed",
            f"Property {name} was removed and the effect is not classified.",
        )
    was_required = name in old_required
    return _change(
        where,
        "property_removed",
        f"Property {name} was removed.",
        backward_ok=new_extra is True,
        forward_ok=not was_required,
        uncertain=False,
        reason=(
            "Old documents may still contain the property. The new schema accepts them only when "
            "extra fields are allowed. New documents omit it. The old schema accepts that only "
            "when the property was not required."
        ),
    )


def _property_added(
    path: str,
    name: str,
    new_required: set[str] | None,
    old_extra: bool | None,
) -> Change:
    where = _join(path, "properties", name)
    if new_required is None or old_extra is None:
        return _uncertain(
            where, "property_added", f"Property {name} was added and the effect is not classified."
        )
    is_required = name in new_required
    detail = (
        f"Property {name} was added as required."
        if is_required
        else f"Optional property {name} was added."
    )
    return _change(
        where,
        "property_added",
        detail,
        backward_ok=not is_required,
        forward_ok=old_extra is True,
        uncertain=False,
        reason=(
            "Old documents lack the property. The new schema accepts that only if it is optional. "
            "New documents may include it. The old schema accepts that only "
            "when extra fields are allowed."
        ),
    )


def _diff_required(old: Mapping[str, Any], new: Mapping[str, Any], path: str) -> list[Change]:
    if "required" not in old and "required" not in new:
        return []
    old_required = _required_set(old)
    new_required = _required_set(new)
    if old_required is None or new_required is None:
        return [
            _uncertain(
                _join(path, "required"), "required_changed", "required is not a list of names."
            )
        ]
    old_names = set(old.get("properties", {}) if isinstance(old.get("properties"), dict) else ())
    new_names = set(new.get("properties", {}) if isinstance(new.get("properties"), dict) else ())
    changes: list[Change] = []
    for name in sorted(new_required - old_required):
        if name in new_names and name not in old_names:
            continue
        changes.append(
            _change(
                _join(path, "required", name),
                "required_added",
                f"{name} is now required.",
                backward_ok=False,
                forward_ok=True,
                uncertain=False,
                reason="An old document may omit the field. A new document includes it.",
            )
        )
    for name in sorted(old_required - new_required):
        if name in old_names and name not in new_names:
            continue
        changes.append(
            _change(
                _join(path, "required", name),
                "required_removed",
                f"{name} is no longer required.",
                backward_ok=True,
                forward_ok=False,
                uncertain=False,
                reason="Old documents still contain the field. A new document may omit it.",
            )
        )
    return changes


def _required_set(schema: Mapping[str, Any]) -> set[str] | None:
    if "required" not in schema:
        return set()
    value = schema["required"]
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return set(value)
    return None


def _diff_type(old: Mapping[str, Any], new: Mapping[str, Any], path: str) -> list[Change]:
    if "type" not in old and "type" not in new:
        return []
    old_types = _type_set(old)
    new_types = _type_set(new)
    if old_types is None or new_types is None:
        return [
            _uncertain(
                _join(path, "type"), "type_changed", "type is not a string or a list of strings."
            )
        ]
    if old_types == new_types:
        return []
    where = _join(path, "type")
    if old_types is _ABSENT:
        return [
            _change(
                where,
                "type_changed",
                "A type constraint was added.",
                backward_ok=False,
                forward_ok=True,
                uncertain=False,
                reason="An old document may use a type the new schema refuses.",
            )
        ]
    if new_types is _ABSENT:
        return [
            _change(
                where,
                "type_changed",
                "A type constraint was removed.",
                backward_ok=True,
                forward_ok=False,
                uncertain=False,
                reason="A new document may use a type the old schema refuses.",
            )
        ]
    if not isinstance(new_types, set) or not isinstance(old_types, set):
        return [
            _uncertain(
                _join(path, "type"), "type_changed", "The type constraint could not be read."
            )
        ]
    if new_types < old_types:
        return [
            _change(
                where,
                "type_changed",
                "The type was narrowed.",
                backward_ok=False,
                forward_ok=True,
                uncertain=False,
                reason="A value the old type allowed may fail the narrower type.",
            )
        ]
    if old_types < new_types:
        return [
            _change(
                where,
                "type_changed",
                "The type was widened.",
                backward_ok=True,
                forward_ok=False,
                uncertain=False,
                reason="A new value may use a type the old schema refuses.",
            )
        ]
    return [
        _change(
            where,
            "type_changed",
            "The type was replaced with a disjoint type.",
            backward_ok=False,
            forward_ok=False,
            uncertain=False,
            reason="The types are disjoint, so each side can refuse the other side.",
        )
    ]


class _Absent:
    """Marker for a keyword that is not present. Distinct from an empty set."""


_ABSENT = _Absent()


def _type_set(schema: Mapping[str, Any]) -> set[str] | _Absent | None:
    if "type" not in schema:
        return _ABSENT
    value = schema["type"]
    if isinstance(value, str):
        return {value}
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return set(value)
    return None


def _diff_enum(old: Mapping[str, Any], new: Mapping[str, Any], path: str) -> list[Change]:
    if "enum" not in old and "enum" not in new:
        return []
    old_values = _enum_set(old)
    new_values = _enum_set(new)
    if old_values is None or new_values is None:
        return [
            _uncertain(
                _join(path, "enum"), "enum_changed", "enum values are not a list of hashable items."
            )
        ]
    if old_values == new_values:
        return []
    where = _join(path, "enum")
    if old_values is _ABSENT:
        return [
            _change(
                where,
                "enum_changed",
                "An enum constraint was added.",
                backward_ok=False,
                forward_ok=True,
                uncertain=False,
                reason="An old value may fall outside the new enum.",
            )
        ]
    if new_values is _ABSENT:
        return [
            _change(
                where,
                "enum_changed",
                "An enum constraint was removed.",
                backward_ok=True,
                forward_ok=False,
                uncertain=False,
                reason="Old values remain valid. A new value may fall outside the old enum.",
            )
        ]
    if not isinstance(old_values, set) or not isinstance(new_values, set):
        return [
            _uncertain(
                _join(path, "enum"), "enum_changed", "The enum constraint could not be read."
            )
        ]
    removed = old_values - new_values
    added = new_values - old_values
    detail_parts: list[str] = []
    if added:
        detail_parts.append("added " + ", ".join(sorted(map(str, added))))
    if removed:
        detail_parts.append("removed " + ", ".join(sorted(map(str, removed))))
    return [
        _change(
            where,
            "enum_changed",
            "Enum values " + "; ".join(detail_parts) + ".",
            backward_ok=not removed,
            forward_ok=not added,
            uncertain=False,
            reason=(
                "A removed enum value can appear in an old document. "
                "An added enum value can appear in a new document and fail the old schema."
            ),
        )
    ]


def _enum_set(schema: Mapping[str, Any]) -> set[Any] | _Absent | None:
    if "enum" not in schema:
        return _ABSENT
    value = schema["enum"]
    if not isinstance(value, list):
        return None
    try:
        return set(value)
    except TypeError:
        return None


def _diff_const(old: Mapping[str, Any], new: Mapping[str, Any], path: str) -> list[Change]:
    if "const" not in old and "const" not in new:
        return []
    if old.get("const") == new.get("const"):
        return []
    where = _join(path, "const")
    if path.endswith("/properties/schema_version") or path == "/properties/schema_version":
        return [
            _change(
                where,
                "version_marker",
                "The schema_version label changed.",
                backward_ok=True,
                forward_ok=True,
                uncertain=False,
                reason=(
                    "schema_version is the contract label checked by check_version. "
                    "It is not scored again as a validation break."
                ),
            )
        ]
    if "const" in old and "const" in new:
        return [
            _change(
                where,
                "const_changed",
                "The const value changed.",
                backward_ok=False,
                forward_ok=False,
                uncertain=False,
                reason="Each schema accepts only its own const value.",
            )
        ]
    if "const" in new:
        return [
            _change(
                where,
                "const_changed",
                "A const constraint was added.",
                backward_ok=False,
                forward_ok=True,
                uncertain=False,
                reason="An old value may differ from the new const.",
            )
        ]
    return [
        _change(
            where,
            "const_changed",
            "A const constraint was removed.",
            backward_ok=True,
            forward_ok=False,
            uncertain=False,
            reason="Old documents carry the old const. A new document may carry another value.",
        )
    ]


def _diff_pattern(old: Mapping[str, Any], new: Mapping[str, Any], path: str) -> list[Change]:
    if "pattern" not in old and "pattern" not in new:
        return []
    if old.get("pattern") == new.get("pattern"):
        return []
    where = _join(path, "pattern")
    if "pattern" in old and "pattern" in new:
        return [
            _uncertain(
                where,
                "pattern_changed",
                "The pattern changed. Regex inclusion is not decided here.",
            )
        ]
    if "pattern" in new:
        return [
            _change(
                where,
                "pattern_changed",
                "A pattern constraint was added.",
                backward_ok=False,
                forward_ok=True,
                uncertain=False,
                reason="An old string may fail the new pattern.",
            )
        ]
    return [
        _change(
            where,
            "pattern_changed",
            "A pattern constraint was removed.",
            backward_ok=True,
            forward_ok=False,
            uncertain=False,
            reason="Old strings remain valid. A new string may fail the old pattern.",
        )
    ]


def _diff_bounds(old: Mapping[str, Any], new: Mapping[str, Any], path: str) -> list[Change]:
    changes: list[Change] = []
    for key in sorted(_LOWER_BOUNDS | _UPPER_BOUNDS):
        if old.get(key) == new.get(key):
            continue
        if key not in old and key not in new:
            continue
        where = _join(path, key)
        old_value = old.get(key)
        new_value = new.get(key)
        if (key in old and not isinstance(old_value, int | float)) or (
            key in new and not isinstance(new_value, int | float)
        ):
            changes.append(_uncertain(where, "bound_changed", f"{key} is not a number."))
            continue
        if key in old and key in new:
            assert isinstance(old_value, int | float)
            assert isinstance(new_value, int | float)
            tightened = new_value > old_value if key in _LOWER_BOUNDS else new_value < old_value
            loosened = new_value < old_value if key in _LOWER_BOUNDS else new_value > old_value
            if not tightened and not loosened:
                continue
        else:
            tightened = key in new
            loosened = key in old
        if tightened:
            changes.append(
                _change(
                    where,
                    "bound_changed",
                    f"{key} was tightened.",
                    backward_ok=False,
                    forward_ok=True,
                    uncertain=False,
                    reason=f"An old value may fall outside the tighter {key}.",
                )
            )
        elif loosened:
            changes.append(
                _change(
                    where,
                    "bound_changed",
                    f"{key} was loosened.",
                    backward_ok=True,
                    forward_ok=False,
                    uncertain=False,
                    reason=f"A new value may fall outside the old {key}.",
                )
            )
    return changes


def _diff_dependent_required(
    old: Mapping[str, Any], new: Mapping[str, Any], path: str
) -> list[Change]:
    if "dependentRequired" not in old and "dependentRequired" not in new:
        return []
    old_map = old.get("dependentRequired", {})
    new_map = new.get("dependentRequired", {})
    if not isinstance(old_map, dict) or not isinstance(new_map, dict):
        return [
            _uncertain(
                _join(path, "dependentRequired"),
                "dependent_required_changed",
                "dependentRequired is not an object.",
            )
        ]
    changes: list[Change] = []
    for name in sorted(set(map(str, old_map)) | set(map(str, new_map))):
        old_deps = _name_list(old_map.get(name)) if name in old_map else set()
        new_deps = _name_list(new_map.get(name)) if name in new_map else set()
        if old_deps is None or new_deps is None:
            changes.append(
                _uncertain(
                    _join(path, "dependentRequired", name),
                    "dependent_required_changed",
                    f"dependentRequired for {name} is not a list of names.",
                )
            )
            continue
        if old_deps == new_deps:
            continue
        added = new_deps - old_deps
        removed = old_deps - new_deps
        changes.append(
            _change(
                _join(path, "dependentRequired", name),
                "dependent_required_changed",
                f"Dependent requirements for {name} changed.",
                backward_ok=not added,
                forward_ok=not removed,
                uncertain=False,
                reason=(
                    "A new dependent name can be absent from an old document. "
                    "A removed dependent name may be absent from a new document."
                ),
            )
        )
    return changes


def _name_list(value: Any) -> set[str] | None:
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return set(value)
    return None


def _diff_all_of(old: Mapping[str, Any], new: Mapping[str, Any], path: str) -> list[Change]:
    if "allOf" not in old and "allOf" not in new:
        return []
    old_list = old.get("allOf")
    new_list = new.get("allOf")
    if not isinstance(old_list, list) or not isinstance(new_list, list):
        return [_uncertain(_join(path, "allOf"), "conditional_changed", "allOf is not a list.")]
    old_index, old_other, old_clash = _index_conditionals(old_list)
    new_index, new_other, new_clash = _index_conditionals(new_list)
    if old_clash or new_clash:
        return [
            _uncertain(
                _join(path, "allOf"),
                "conditional_changed",
                "Two conditional branches share the same if, so the difference is not classified.",
            )
        ]
    changes: list[Change] = []
    if _canonical_list(old_other) != _canonical_list(new_other):
        changes.append(
            _uncertain(
                _join(path, "allOf"),
                "conditional_changed",
                "An allOf entry without if/then changed, and that shape is not classified.",
            )
        )
    for label in sorted(set(old_index) - set(new_index)):
        changes.append(
            _uncertain(
                _join(path, "allOf", label),
                "conditional_removed",
                f"Conditional branch {label} was removed and is not classified safely.",
            )
        )
    for label in sorted(set(new_index) - set(old_index)):
        changes.append(
            _uncertain(
                _join(path, "allOf", label),
                "conditional_added",
                f"Conditional branch {label} was added. A new branch is not classified safely.",
            )
        )
    for label in sorted(set(old_index) & set(new_index)):
        changes.extend(
            _diff_branch(old_index[label], new_index[label], _join(path, "allOf", label))
        )
    return changes


def _diff_branch(old: Mapping[str, Any], new: Mapping[str, Any], path: str) -> list[Change]:
    changes: list[Change] = []
    for side in ("then", "else"):
        old_has = side in old
        new_has = side in new
        if not old_has and not new_has:
            continue
        if old_has != new_has or type(old.get(side)) is not type(new.get(side)):
            changes.append(
                _uncertain(
                    _join(path, side),
                    "conditional_changed",
                    f"The {side} side of a conditional changed shape and is not classified safely.",
                )
            )
            continue
        changes.extend(_diff(old.get(side), new.get(side), _join(path, side)))
    ignored = {"if", "then", "else"}
    for key in sorted((set(old) | set(new)) - ignored):
        if old.get(key) != new.get(key):
            changes.append(
                _uncertain(
                    _join(path, key),
                    "conditional_changed",
                    f"Conditional keyword {key} changed and is not classified safely.",
                )
            )
    return changes


def _index_conditionals(
    entries: list[Any],
) -> tuple[dict[str, Mapping[str, Any]], list[Any], bool]:
    indexed: dict[str, Mapping[str, Any]] = {}
    others: list[Any] = []
    clash = False
    for entry in entries:
        if not isinstance(entry, dict) or "if" not in entry:
            others.append(entry)
            continue
        label = _if_label(entry["if"])
        if label in indexed:
            clash = True
        indexed[label] = entry
    return indexed, others, clash


def _if_label(if_schema: Any) -> str:
    if isinstance(if_schema, dict):
        props = if_schema.get("properties")
        if isinstance(props, dict):
            bits: list[str] = []
            for name in sorted(props):
                spec = props[name]
                if isinstance(spec, dict) and "const" in spec and isinstance(spec["const"], str):
                    bits.append(f"{name}={spec['const']}")
            if bits:
                return ",".join(bits)
    return "if"


def _canonical_list(values: list[Any]) -> list[str]:
    return sorted(json.dumps(value, sort_keys=True, separators=(",", ":")) for value in values)


def _diff_leftovers(old: Mapping[str, Any], new: Mapping[str, Any], path: str) -> list[Change]:
    changes: list[Change] = []
    for key in sorted((set(old) | set(new)) - _HANDLED):
        if old.get(key) == new.get(key):
            continue
        changes.append(
            _uncertain(
                _join(path, key),
                "unclassified",
                f"Keyword {key} changed and is not classified safely.",
            )
        )
    return changes


def _join(path: str, *tokens: str) -> str:
    built = path
    for token in tokens:
        escaped = token.replace("~", "~0").replace("/", "~1")
        built = f"{built}/{escaped}"
    return built or "/"


def _change(
    path: str,
    kind: str,
    detail: str,
    *,
    backward_ok: bool,
    forward_ok: bool,
    uncertain: bool,
    reason: str,
) -> Change:
    return Change(
        path=path or "/",
        kind=kind,
        detail=detail,
        backward_ok=backward_ok,
        forward_ok=forward_ok,
        uncertain=uncertain,
        reason=reason,
    )


def _uncertain(path: str, kind: str, detail: str) -> Change:
    return _change(
        path,
        kind,
        detail,
        backward_ok=False,
        forward_ok=False,
        uncertain=True,
        reason="The change is not classified safely, so both directions count as breaking.",
    )


def _parse_version(version: str) -> tuple[int, int, int] | None:
    parts = version.split(".")
    if len(parts) != 3:
        return None
    numbers: list[int] = []
    for part in parts:
        if not part.isdigit():
            return None
        if len(part) > 1 and part.startswith("0"):
            return None
        numbers.append(int(part))
    return numbers[0], numbers[1], numbers[2]


def _actual_bump(old: tuple[int, int, int], new: tuple[int, int, int]) -> ActualBump:
    if new < old:
        return "downgrade"
    if new[0] > old[0]:
        return "major"
    if new[1] > old[1]:
        return "minor"
    if new[2] > old[2]:
        return "patch"
    return "none"
