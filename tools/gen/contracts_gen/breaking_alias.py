# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The alias rule of docs/contract/versioning.md and the equivalence check: a schema replaced by a bare ``$ref``
to an equal one, and changes that accept the same instances."""

from __future__ import annotations

from typing import Any

from .breaking_model import BreakingChange, Scope
from .breaking_schema import (
    ANNOTATIONS,
    DATA_KEYWORDS,
    EQUIVALENT_SCHEMA_MAPS,
    MAX_ALIAS_REACH,
    MAX_REF_DEPTH,
    SCHEMA_MAPS,
    _nested_refs,
    _pointer_target,
    _ref_target,
    _semantic,
    _without_version,
    same_json,
)


def _alias_changes(old: Any, new: Any, pointer: str, scope: Scope) -> list[BreakingChange] | None:
    """The alias rule (docs/contract/versioning.md): a schema, a ``$defs`` entry or an inline one,
    replaced by a bare ``$ref`` to a schema equal to the old one apart from annotations, is unchanged.

    ``[]`` when ``new`` is such an alias, a ``ref-unresolved`` change when its ``$ref`` resolves to no
    schema, and ``None`` when the rule doesn't apply and the schemas are compared as usual. The
    ``$ref``s inside both schemas are compared by the schema they end at, through aliases, so a target
    equal in text but pointing at other schemas isn't equal. Values compare by JSON type (``same_json``).

    Limit: the equal-definition exemption covers object schemas only; an alias under ``not`` or to a
    boolean schema is reported as a change, so review it by hand. The error is conservative: it reports
    too much, never too little.
    """
    if not scope.contracts or not _is_alias(new) or same_json(_semantic(old), _semantic(new)):
        return None
    target = _alias_target(scope.rel_path, new["$ref"], scope.contracts)
    if target is None:
        return [BreakingChange(f"{pointer}/$ref", "ref-unresolved", f"{new['$ref']} names no schema")]
    target_path, target_schema = target
    old_refs = _absolute_refs(old, scope.rel_path, scope.contracts)
    if same_json(_semantic(old_refs), _semantic(_absolute_refs(target_schema, target_path, scope.contracts))):
        return []
    return None


def _is_alias(schema: Any) -> bool:
    """Whether ``schema``'s one validation keyword is a ``$ref``."""
    return (
        isinstance(schema, dict)
        and isinstance(schema.get("$ref"), str)
        and set(_semantic(schema)) == {"$ref"}
    )


def _alias_target(rel_path: str, ref: str, contracts: dict[str, Any]) -> tuple[str, Any] | None:
    """``(contract path, schema)`` that ``ref`` in contract ``rel_path`` names, following the aliases it
    passes, or ``None`` when one of them names no schema."""
    for _ in range(MAX_REF_DEPTH):
        target_path, fragment = _ref_target(rel_path, ref)
        target = _pointer_target(contracts.get(target_path), fragment)
        if target is None:
            return None
        if not _is_alias(target):
            return target_path, target
        rel_path, ref = target_path, target["$ref"]
    return None


def _absolute_refs(node: Any, rel_path: str, contracts: dict[str, Any]) -> Any:
    """``node`` with each ``$ref`` replaced by ``<contract path>#<JSON pointer>`` of the schema it ends at,
    through aliases; a ``$ref`` that names no schema is made absolute as it is."""
    if isinstance(node, list):
        return [_absolute_refs(item, rel_path, contracts) for item in node]
    if not isinstance(node, dict):
        return node
    result = {}
    for key, value in node.items():
        if key in DATA_KEYWORDS or key in ANNOTATIONS or key.startswith("x-"):
            result[key] = value
        elif key == "$ref" and isinstance(value, str):
            result[key] = _absolute_ref(rel_path, value, contracts)
        elif key in SCHEMA_MAPS and isinstance(value, dict):
            result[key] = {
                name: _absolute_refs(schema, rel_path, contracts) for name, schema in value.items()
            }
        else:
            result[key] = _absolute_refs(value, rel_path, contracts)
    return result


def _absolute_ref(rel_path: str, ref: str, contracts: dict[str, Any]) -> str:
    target_path, fragment = _ref_target(rel_path, ref)
    for _ in range(MAX_REF_DEPTH):
        target = _pointer_target(contracts.get(target_path), fragment)
        if not _is_alias(target):
            break
        target_path, fragment = _ref_target(target_path, target["$ref"])
    return f"{target_path}#{fragment}"


def _equivalent(old: Any, new: Any, scope: Scope) -> bool:
    """Whether annotation-free ``old`` and ``new`` are equal apart from the order of ``required`` lists and
    from schemas that the alias rule (``_alias_changes``) proves unchanged, to a target that didn't change."""
    if same_json(old, new) or (
        _alias_changes(old, new, "", scope) == [] and _alias_targets_unchanged(new["$ref"], scope)
    ):
        return True
    if isinstance(old, dict) and isinstance(new, dict):
        return old.keys() == new.keys() and all(
            _equivalent_entry(key, old[key], new[key], scope) for key in old
        )
    if isinstance(old, list) and isinstance(new, list):
        return len(old) == len(new) and all(_equivalent(o, n, scope) for o, n in zip(old, new, strict=True))
    return False


def _alias_targets_unchanged(ref: str, scope: Scope) -> bool:
    """Whether every schema that ``ref`` reaches, through its chain and every ``$ref`` nested inside the
    schemas it reaches, is the same at the base and now, ignoring ``x-version``. An alias that reaches a
    schema that changed is no equivalent change; past ``MAX_ALIAS_REACH`` schemas it isn't proved either."""
    pending = [(scope.rel_path, ref)]
    seen: set[tuple[str, str]] = set()
    while pending:
        target = _ref_target(*pending.pop())
        if target in seen:
            continue
        seen.add(target)
        if len(seen) > MAX_ALIAS_REACH:
            return False
        rel_path, fragment = target
        now = _pointer_target(scope.contracts.get(rel_path), fragment)
        before = _pointer_target(scope.base.get(rel_path), fragment)
        if before is None or not same_json(_without_version(before), _without_version(now)):
            return False
        pending.extend((rel_path, nested) for nested in _nested_refs(now))
    return True


def _equivalent_entry(keyword: str, old: Any, new: Any, scope: Scope) -> bool:
    if keyword in EQUIVALENT_SCHEMA_MAPS and isinstance(old, dict) and isinstance(new, dict):
        return old.keys() == new.keys() and all(_equivalent(old[name], new[name], scope) for name in old)
    if keyword == "required" and isinstance(old, list) and isinstance(new, list):
        return same_json(sorted(map(str, old)), sorted(map(str, new)))
    return same_json(old, new) if keyword in DATA_KEYWORDS else _equivalent(old, new, scope)
