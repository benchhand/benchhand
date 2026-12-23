# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The comparison of two schemas: ``compare`` walks both in parallel and applies each rule of ``RULES``."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

from .breaking_alias import _alias_changes
from .breaking_model import _NO_SCOPE, BreakingChange, Scope
from .breaking_schema import (
    ANNOTATIONS,
    BOUND_DEFAULTS,
    BRANCH_EVALUATORS,
    COVARIANT_SINGLES,
    DATA_KEYWORDS,
    EVALUATING_KEYWORDS,
    EXACT_KEYWORDS,
    ITEM_EVALUATORS,
    LOWER_BOUNDS,
    PROPERTY_EVALUATORS,
    ROOT,
    RULE_KEYWORDS,
    SCHEMA_MAPS,
    STRICT_KEYWORDS,
    UNEVALUATED,
    UPPER_BOUNDS,
    WALKED_KEYWORDS,
    _escape,
    _json_text,
    _semantic,
    _types,
    _without_definitions,
    same_json,
)
from .breaking_strict import disjoint_branches


def _compare_contract(
    old: dict[str, Any], new: dict[str, Any], strict: set[str], scope: Scope
) -> Iterator[BreakingChange]:
    if ROOT in strict:
        yield from _must_match(old, new, "")
        return
    old_defs, new_defs = old.get("$defs", {}), new.get("$defs", {})
    shared = sorted(strict & old_defs.keys() & new_defs.keys())
    for name in shared:
        pointer = f"/$defs/{_escape(name)}"
        alias = _alias_changes(old_defs[name], new_defs[name], pointer, scope)
        yield from _must_match(old_defs[name], new_defs[name], pointer) if alias is None else alias
    yield from compare(_without_definitions(old, shared), _without_definitions(new, shared), "", scope)


def compare(old: Any, new: Any, pointer: str = "", scope: Scope = _NO_SCOPE) -> Iterator[BreakingChange]:
    """Every breaking change from schema ``old`` to schema ``new``, walking both in parallel.

    A ``$defs`` entry that another schema references under a strict keyword needs
    :func:`compare_contracts`, which compares it for equality instead. ``scope`` resolves the
    ``$ref``s of a ``oneOf`` for the disjointness proof and of the alias rule.
    """
    if isinstance(old, bool) or isinstance(new, bool):
        yield from _boolean_schema(old, new, pointer)
        return
    if not isinstance(old, dict) or not isinstance(new, dict):
        yield from _must_match(old, new, pointer)
        return
    alias = _alias_changes(old, new, pointer, scope)
    if alias is not None:
        yield from alias
        return
    for rule in RULES:
        yield from rule(old, new, pointer, scope)


def _boolean_schema(old: Any, new: Any, pointer: str) -> Iterator[BreakingChange]:
    if new is False and old is not False:
        yield BreakingChange(pointer, "schema-closed", "the schema now rejects everything")
    elif old is True and _semantic(new) not in (True, {}):
        yield BreakingChange(
            pointer, "schema-constrained", "a schema that accepted everything now has constraints"
        )
    elif not (old is True or old is False or (isinstance(old, dict) and new is True)):
        yield from _must_match(old, new, pointer)


def _must_match(old: Any, new: Any, pointer: str) -> Iterator[BreakingChange]:
    if not same_json(_semantic(old), _semantic(new)):
        yield BreakingChange(
            pointer,
            "unproven-change",
            "changed where the check can't prove that every instance accepted before is still accepted",
        )


def _removed_entries(
    old: dict[str, Any], new: dict[str, Any], pointer: str, _scope: Scope
) -> Iterator[BreakingChange]:
    for keyword, rule in (("$defs", "definition-removed"), ("properties", "property-removed")):
        for name in old.get(keyword, {}):
            if name not in new.get(keyword, {}):
                yield BreakingChange(f"{pointer}/{keyword}/{_escape(name)}", rule, f"{name!r} was removed")


def _required_added(
    old: dict[str, Any], new: dict[str, Any], pointer: str, _scope: Scope
) -> Iterator[BreakingChange]:
    added = sorted(set(new.get("required", [])) - set(old.get("required", [])))
    if added:
        yield BreakingChange(f"{pointer}/required", "required-added", f"newly required: {', '.join(added)}")
    for name, needs in new.get("dependentRequired", {}).items():
        extra = sorted(set(needs) - set(old.get("dependentRequired", {}).get(name, [])))
        if extra:
            yield BreakingChange(
                f"{pointer}/dependentRequired/{_escape(name)}", "required-added", f"newly required: {extra}"
            )


def _type_narrowed(
    old: dict[str, Any], new: dict[str, Any], pointer: str, _scope: Scope
) -> Iterator[BreakingChange]:
    if "type" not in new:
        return
    old_types = _types(old.get("type"))
    new_types = _types(new["type"])
    if "number" in new_types:
        new_types.add("integer")
    lost = sorted(old_types - new_types)
    if lost:
        yield BreakingChange(f"{pointer}/type", "type-narrowed", f"no longer accepts {', '.join(lost)}")


def _enum_narrowed(
    old: dict[str, Any], new: dict[str, Any], pointer: str, _scope: Scope
) -> Iterator[BreakingChange]:
    if "enum" not in new:
        return
    if "enum" not in old:
        yield BreakingChange(f"{pointer}/enum", "enum-added", "values are now restricted to an enum")
        return
    kept = {_json_text(value) for value in new["enum"]}
    removed = [value for value in old["enum"] if _json_text(value) not in kept]
    if removed:
        yield BreakingChange(f"{pointer}/enum", "enum-value-removed", f"removed: {json.dumps(removed)}")


def _exact_changed(
    old: dict[str, Any], new: dict[str, Any], pointer: str, _scope: Scope
) -> Iterator[BreakingChange]:
    for keyword in EXACT_KEYWORDS:
        if keyword in new and (keyword not in old or not same_json(old[keyword], new[keyword])):
            yield BreakingChange(
                f"{pointer}/{_escape(keyword)}",
                f"{keyword.lstrip('$')}-changed",
                f"{json.dumps(old.get(keyword))} -> {json.dumps(new[keyword])}",
            )


def _bounds_tightened(
    old: dict[str, Any], new: dict[str, Any], pointer: str, _scope: Scope
) -> Iterator[BreakingChange]:
    for keyword in LOWER_BOUNDS + UPPER_BOUNDS:
        after = new.get(keyword, BOUND_DEFAULTS.get(keyword))
        if after is None:
            continue
        before = old.get(keyword, BOUND_DEFAULTS.get(keyword))
        if before is None or (after > before if keyword in LOWER_BOUNDS else after < before):
            yield BreakingChange(f"{pointer}/{keyword}", "bound-tightened", f"{before} -> {after}")
    if new.get("uniqueItems") is True and old.get("uniqueItems") is not True:
        yield BreakingChange(f"{pointer}/uniqueItems", "bound-tightened", "items must now be unique")


def _strict_changed(
    old: dict[str, Any], new: dict[str, Any], pointer: str, scope: Scope
) -> Iterator[BreakingChange]:
    for keyword in STRICT_KEYWORDS:
        if keyword not in new:
            continue
        if keyword == "dependentSchemas":
            yield from _dependent_schemas(old, new, pointer)
        elif keyword not in old:
            yield BreakingChange(f"{pointer}/{keyword}", "constraint-added", f"{keyword} was added")
        elif keyword == "oneOf" and disjoint_branches(new["oneOf"], scope):
            yield from _branch_pairs(old["oneOf"], new["oneOf"], f"{pointer}/oneOf", scope)
        else:
            yield from _must_match(old[keyword], new[keyword], f"{pointer}/{keyword}")


def _dependent_schemas(old: dict[str, Any], new: dict[str, Any], pointer: str) -> Iterator[BreakingChange]:
    """Each ``dependentSchemas`` entry of ``new`` on its own. An entry ``old`` had must stay the same, and one that
    ``new`` drops is reported, because the properties its subschema evaluated become unevaluated, which an
    ``unevaluatedProperties`` keyword can refuse. A new entry is a widening when ``old``'s ``dependentRequired``
    entry for its property implies it (``_implied``), and a constraint otherwise."""
    before = old.get("dependentSchemas", {})
    after = new["dependentSchemas"]
    for name in sorted(before.keys() - after.keys()):
        yield BreakingChange(
            f"{pointer}/dependentSchemas/{_escape(name)}",
            "unproven-change",
            f"dependentSchemas entry {name!r} was removed",
        )
    for name, schema in after.items():
        location = f"{pointer}/dependentSchemas/{_escape(name)}"
        if name in before:
            yield from _must_match(before[name], schema, location)
        elif not _implied(old.get("dependentRequired", {}).get(name), schema):
            yield BreakingChange(location, "constraint-added", f"dependentSchemas entry {name!r} was added")


def _implied(needs: Any, schema: Any) -> bool:
    """Whether every instance that meets the old ``dependentRequired`` list ``needs`` meets ``schema``: it asks only
    for some of ``needs``, alone or as one branch of an ``anyOf``."""
    if not isinstance(needs, list):
        return False
    schema = _semantic(schema)
    branches = schema["anyOf"] if isinstance(schema, dict) and schema.keys() == {"anyOf"} else [schema]
    return any(
        isinstance(branch, dict) and branch.keys() == {"required"} and set(branch["required"]) <= set(needs)
        for branch in branches
    )


def _evaluation_dropped(
    old: dict[str, Any], new: dict[str, Any], pointer: str, scope: Scope
) -> Iterator[BreakingChange]:
    """A removed keyword, ``allOf`` branch, or branch replaced by ``true``, that evaluated properties or items.

    On its own, removing it drops a constraint. An ``unevaluated*`` keyword that can refuse, in any new
    contract or in ``new``, now refuses the properties or items that it evaluated, as it can one that
    an old instance carries. Items feed only ``unevaluatedItems`` and properties only
    ``unevaluatedProperties``.
    """
    dropped = _dropped_evaluators(old, new)
    if not dropped:
        return
    refusing = _refusing_unevaluated(new, scope)
    for location, fed in dropped:
        if refusing & fed:
            yield BreakingChange(
                f"{pointer}/{location}",
                "evaluation-dropped",
                f"{location} no longer evaluates properties or items that an unevaluated keyword refuses",
            )


def _dropped_evaluators(old: dict[str, Any], new: dict[str, Any]) -> list[tuple[str, set[str]]]:
    """``(location, unevaluated keywords it fed)`` for each evaluator ``new`` lost."""
    dropped = [
        (keyword, _fed_by(keyword))
        for keyword in EVALUATING_KEYWORDS
        if keyword in old and keyword not in new
    ]
    if len(new.get("allOf", [])) < len(old.get("allOf", [])):
        dropped.append(("allOf", set(UNEVALUATED)))
    for keyword in ("allOf", "anyOf", "oneOf"):
        dropped.extend(_branches_replaced_by_true(keyword, old.get(keyword), new.get(keyword)))
    return dropped


def _branches_replaced_by_true(keyword: str, old: Any, new: Any) -> Iterator[tuple[str, set[str]]]:
    """A branch that evaluated something and is now ``true`` at the same index: ``compare`` accepts the
    widening, but the branch's annotations are gone."""
    if not isinstance(old, list) or not isinstance(new, list):
        return
    for index, (before, after) in enumerate(zip(old, new, strict=False)):
        if after is True and isinstance(before, dict):
            fed = set().union(*(_fed_by(name) for name in before if name in BRANCH_EVALUATORS))
            if fed:
                yield f"{keyword}/{index}", fed


def _fed_by(keyword: str) -> set[str]:
    if keyword in ITEM_EVALUATORS:
        return {"unevaluatedItems"}
    if keyword in PROPERTY_EVALUATORS:
        return {"unevaluatedProperties"}
    return set(UNEVALUATED)


def _refusing_unevaluated(new: dict[str, Any], scope: Scope) -> set[str]:
    """The ``unevaluated*`` keywords with a subschema other than ``true``, in ``new`` or any new contract."""
    refusing = _refusing_keywords(new)
    for contract in scope.contracts.values():
        refusing |= _refusing_keywords(contract)
    return refusing


def _refusing_keywords(node: Any) -> set[str]:
    """The ``unevaluated*`` keywords with a subschema other than ``true`` in the schemas in ``node``."""
    if isinstance(node, list):
        return set().union(*(_refusing_keywords(item) for item in node))
    if not isinstance(node, dict):
        return set()
    return set().union(
        *(
            _keyword_refusing(key, value)
            for key, value in node.items()
            if not (key in DATA_KEYWORDS or key in ANNOTATIONS or key.startswith("x-"))
        )
    )


def _keyword_refusing(keyword: str, value: Any) -> set[str]:
    refusing = {keyword} if keyword in UNEVALUATED and _semantic(value) not in (True, {}) else set()
    if keyword in SCHEMA_MAPS and isinstance(value, dict):
        return refusing.union(*(_refusing_keywords(schema) for schema in value.values()))
    return refusing | _refusing_keywords(value)


def _other_keywords(
    old: dict[str, Any], new: dict[str, Any], pointer: str, _scope: Scope
) -> Iterator[BreakingChange]:
    """Keywords without a rule, such as ``prefixItems`` or ``patternProperties``: any change counts."""
    handled = RULE_KEYWORDS | WALKED_KEYWORDS | ANNOTATIONS | set(STRICT_KEYWORDS)
    for keyword in sorted((old.keys() | new.keys()) - handled):
        if not keyword.startswith("x-"):
            yield from _must_match(
                old.get(keyword, _MISSING), new.get(keyword, _MISSING), f"{pointer}/{_escape(keyword)}"
            )


def _properties(
    old: dict[str, Any], new: dict[str, Any], pointer: str, scope: Scope
) -> Iterator[BreakingChange]:
    old_properties = old.get("properties", {})
    unlisted = _unlisted_property_schema(old)
    for name, schema in new.get("properties", {}).items():
        location = f"{pointer}/properties/{_escape(name)}"
        if name in old_properties:
            yield from compare(old_properties[name], schema, location, scope)
        elif unlisted is not None:
            yield from compare(unlisted, schema, location, scope)


def _unlisted_property_schema(old: dict[str, Any]) -> Any:
    """The schema ``old`` applied to a property it didn't list, or ``None`` when it accepted any value.

    A new optional property of an object that accepts any other property is a minor change
    (docs/contract/versioning.md), so that case isn't compared.
    """
    if old.get("patternProperties"):
        return True  # the property may match a pattern; report any constraint on it
    additional = old.get("additionalProperties", True)
    return None if _semantic(additional) in (True, {}) else additional


def _definitions(
    old: dict[str, Any], new: dict[str, Any], pointer: str, scope: Scope
) -> Iterator[BreakingChange]:
    old_definitions = old.get("$defs", {})
    for name, schema in new.get("$defs", {}).items():
        if name in old_definitions:
            yield from compare(old_definitions[name], schema, f"{pointer}/$defs/{_escape(name)}", scope)


def _singles(
    old: dict[str, Any], new: dict[str, Any], pointer: str, scope: Scope
) -> Iterator[BreakingChange]:
    for keyword in COVARIANT_SINGLES:
        if keyword in old or keyword in new:
            yield from compare(old.get(keyword, True), new.get(keyword, True), f"{pointer}/{keyword}", scope)


def _branches(
    old: dict[str, Any], new: dict[str, Any], pointer: str, scope: Scope
) -> Iterator[BreakingChange]:
    # An absent anyOf is anyOf [true].
    if "anyOf" in new:
        yield from _branch_pairs(old.get("anyOf", [True]), new["anyOf"], f"{pointer}/anyOf", scope)
    # An absent allOf is allOf []; a new branch is compared with true.
    old_all = old.get("allOf", [])
    for index, after in enumerate(new.get("allOf", [])):
        before = old_all[index] if index < len(old_all) else True
        yield from compare(before, after, f"{pointer}/allOf/{index}", scope)


def _branch_pairs(old: list[Any], new: list[Any], pointer: str, scope: Scope) -> Iterator[BreakingChange]:
    """Alternatives (``anyOf``): each old branch is compared with the new branch at its index."""
    if len(new) < len(old):
        yield BreakingChange(pointer, "branches-reduced", f"{len(old)} -> {len(new)} branches")
    for index, (before, after) in enumerate(zip(old, new, strict=False)):
        yield from compare(before, after, f"{pointer}/{index}", scope)


_MISSING = object()


RULES: tuple[Callable[[dict[str, Any], dict[str, Any], str, Scope], Iterator[BreakingChange]], ...] = (
    _removed_entries,
    _required_added,
    _type_narrowed,
    _enum_narrowed,
    _exact_changed,
    _bounds_tightened,
    _strict_changed,
    _evaluation_dropped,
    _other_keywords,
    _properties,
    _definitions,
    _singles,
    _branches,
)
