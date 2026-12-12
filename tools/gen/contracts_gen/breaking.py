# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Breaking-change check: each published contract against its version at the last release tag.

It compares the published schemas (``SCHEMAS_OUT``), which have the same paths before and after the move to
TypeSpec, rather than the sources under contracts/.

The rules are documented in docs/contract/versioning.md. A change is breaking when an instance that
the old schema accepted can be rejected by the new one, or when a published definition disappears.
Such a change needs a higher major ``x-version`` at 1.0 and above. On a 0.x version, a higher minor
``x-version`` announces it (semver §4; ADR-0026, cut 13).

The check is conservative: it accepts only changes it can show to be widenings. Any other change to a
validation keyword is reported as ``unproven-change``.
"""

from __future__ import annotations

import json
import posixpath
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from .sources import SCHEMA_SUFFIX, SCHEMAS_OUT, load_contracts

RELEASE_TAG_PATTERN = "v[0-9]*"

ANNOTATIONS = frozenset(
    ("title", "description", "$comment", "examples", "default", "deprecated", "readOnly", "writeOnly")
    + ("format",)  # an annotation in both validators (docs/contract/versioning.md)
)
"""Keywords that never reject an instance; ``x-*`` keywords are annotations too."""
DATA_KEYWORDS = ("const", "enum", "required", "dependentRequired")
"""Keywords whose values are instance data or property names, never schemas."""
SCHEMA_MAPS = ("properties", "patternProperties", "$defs", "dependentSchemas")
EQUIVALENT_SCHEMA_MAPS = (*SCHEMA_MAPS, "definitions")
"""The keywords whose values map names to schemas, which ``_equivalent`` walks whatever the names are."""

LOWER_BOUNDS = ("minimum", "exclusiveMinimum", "minLength", "minItems", "minProperties", "minContains")
UPPER_BOUNDS = ("maximum", "exclusiveMaximum", "maxLength", "maxItems", "maxProperties", "maxContains")
BOUND_DEFAULTS = {"minContains": 1}
EXACT_KEYWORDS = ("$ref", "const", "pattern", "multipleOf", "contentMediaType", "contentEncoding")
RULE_KEYWORDS = frozenset(
    ("type", "enum", "required", "dependentRequired", "uniqueItems", *EXACT_KEYWORDS)
    + LOWER_BOUNDS
    + UPPER_BOUNDS
)
COVARIANT_SINGLES = (
    "items",
    "additionalProperties",
    "unevaluatedProperties",
    "unevaluatedItems",
    "propertyNames",
    "then",
    "else",
)
"""An absent subschema here means ``true``, and a wider subschema never makes the parent reject more."""
WALKED_KEYWORDS = frozenset(("properties", "$defs", "allOf", "anyOf", *COVARIANT_SINGLES))
STRICT_KEYWORDS = ("oneOf", "not", "if", "contains", "dependentSchemas")
"""Removing one of these drops a constraint, but any other change can make the parent reject more,
even when the subschema got wider: a wider ``oneOf`` branch can overlap another, ``not`` and ``if``
invert their subschema, and ``contains`` is bounded by ``maxContains``. A ``oneOf`` whose branches are
provably disjoint is the exception: it behaves like ``anyOf``. Removing one drops a constraint, which is a
widening unless an ``unevaluated*`` keyword can refuse what the subschema evaluated (``EVALUATING_KEYWORDS``).
``dependentSchemas`` is compared entry by entry (``_dependent_schemas``)."""
ITEM_EVALUATORS = ("items", "prefixItems", "contains")
PROPERTY_EVALUATORS = ("properties", "patternProperties", "additionalProperties", "dependentSchemas")
APPLICATOR_EVALUATORS = (
    "$ref",
    "allOf",
    "anyOf",
    "oneOf",
    "if",
    "then",
    "else",
    "unevaluatedProperties",
    "unevaluatedItems",
)
"""The keywords whose subschema marks instance members as evaluated. Items and properties each feed only
their own ``unevaluated*`` keyword. An applicator, or a nested ``unevaluated*``, can pass on either kind."""
EVALUATING_KEYWORDS = tuple(
    keyword
    for keyword in (*ITEM_EVALUATORS, *PROPERTY_EVALUATORS, *APPLICATOR_EVALUATORS)
    if keyword not in ("properties", "patternProperties", "prefixItems", "allOf")
)
"""The evaluators whose removal ``_evaluation_dropped`` checks. ``not`` isn't here: a ``not`` subschema must
fail, so it never evaluates anything. ``properties``, ``patternProperties`` and ``prefixItems`` have their
own rules, which report a removal, and ``allOf`` is checked by its branch count."""
BRANCH_EVALUATORS = frozenset((*ITEM_EVALUATORS, *PROPERTY_EVALUATORS, *APPLICATOR_EVALUATORS))
UNEVALUATED = ("unevaluatedProperties", "unevaluatedItems")
ROOT = ""
"""The name under which a whole contract, rather than one ``$defs`` entry, is a strict target."""
MAX_REF_DEPTH = 16
# How many schemas an alias's equivalence check follows before it stops treating the change as proved.
MAX_ALIAS_REACH = 256


@dataclass(frozen=True)
class BreakingChange:
    pointer: str
    """JSON pointer into the schema where the change is."""
    rule: str
    detail: str


@dataclass(frozen=True)
class ContractReport:
    rel_path: str
    old_version: str | None
    new_version: str | None
    changes: tuple[BreakingChange, ...]
    equivalent: bool = False
    """The change is proven to accept the same instances: at most annotations, the order of a ``required``
    list, or an equivalent ``$ref`` alias differ (``_equivalent``)."""

    @property
    def allowed(self) -> bool:
        """No breaking change, or an ``x-version`` bump that announces them (``_announces_break``)."""
        if not self.changes:
            return True
        return _announces_break(self.old_version, self.new_version)


class GitError(Exception):
    """git failed while reading the release tag."""


@dataclass(frozen=True)
class Scope:
    """The new contracts and the path of the one being walked, for resolving ``$ref``s."""

    contracts: dict[str, Any]
    rel_path: str
    base: dict[str, Any] = field(default_factory=dict)
    """The contracts at the base, to tell whether the target of an alias changed (``_alias_targets_unchanged``)."""

    def resolve(self, schema: Any) -> tuple[Any, Scope]:
        """Follow ``$ref``s from ``schema`` to a schema that has none, or that can't be resolved.

        The target alone is a superset of a ``$ref`` with sibling keywords, which is what the disjointness
        proof needs.
        """
        scope = self
        for _ in range(MAX_REF_DEPTH):
            if not (isinstance(schema, dict) and isinstance(schema.get("$ref"), str)):
                break
            target_path, fragment = _ref_target(scope.rel_path, schema["$ref"])
            target = _pointer_target(scope.contracts.get(target_path), fragment)
            if target is None:
                break
            schema, scope = target, Scope(scope.contracts, target_path, scope.base)
        return schema, scope


_NO_SCOPE = Scope({}, "")


def last_release_tag(repo_root: Path) -> str | None:
    """The nearest ``v*`` tag reachable from HEAD, or ``None`` when there is none."""
    git_output(repo_root, "rev-parse", "--verify", "HEAD")  # not a repository is an error, not "no tag"
    result = git_output(
        repo_root, "describe", "--tags", "--abbrev=0", f"--match={RELEASE_TAG_PATTERN}", check=False
    )
    return result.strip() or None


def check_against(repo_root: Path, base: str) -> list[ContractReport]:
    """Compare the published contracts in the working tree with those at git revision ``base``."""
    new = {contract.rel_path: contract.schema for contract in load_contracts(repo_root / SCHEMAS_OUT)}
    return compare_contracts(contracts_at(repo_root, base), new)


def compare_contracts(old: dict[str, Any], new: dict[str, Any]) -> list[ContractReport]:
    """A report for each old contract, keyed by path below contracts/, against the new contracts."""
    strict = strict_definitions(new)
    reports = []
    for rel_path in sorted(old):
        old_schema, new_schema = old[rel_path], new.get(rel_path)
        if new_schema is None:
            change = BreakingChange("", "schema-removed", f"{rel_path} was removed")
            reports.append(ContractReport(rel_path, old_schema.get("x-version"), None, (change,)))
            continue
        scope = Scope(new, rel_path, old)
        changes = tuple(_compare_contract(old_schema, new_schema, strict.get(rel_path, set()), scope))
        equivalent = not changes and _equivalent(_semantic(old_schema), _semantic(new_schema), scope)
        reports.append(
            ContractReport(
                rel_path, old_schema.get("x-version"), new_schema.get("x-version"), changes, equivalent
            )
        )
    return reports


def strict_definitions(contracts: dict[str, Any]) -> dict[str, set[str]]:
    """Per contract, the ``$defs`` names (``ROOT`` for the whole contract) that must not change.

    These are the targets of a ``$ref`` under a strict keyword such as ``oneOf``, and everything they
    reference in turn: the check can't tell whether a change to them makes the referrer reject more.
    """
    found: dict[str, set[str]] = {}
    pending = [
        (rel_path, ref)
        for rel_path, schema in contracts.items()
        for ref in _strict_refs(schema, Scope(contracts, rel_path))
    ]
    while pending:
        rel_path, ref = pending.pop()
        target_path, fragment = _ref_target(rel_path, ref)
        name = _definition_name(fragment)
        target = _definition(contracts.get(target_path), name)
        if target is None or name in found.setdefault(target_path, set()):
            continue
        found[target_path].add(name)
        pending += [(target_path, inner) for inner in _strict_refs(target, _NO_SCOPE, strict=True)]
    return found


def disjoint_branches(branches: list[Any], scope: Scope) -> bool:
    """Whether no instance can match two of ``branches``, so that a ``oneOf`` of them is an ``anyOf``.

    Two branches are disjoint when their types don't overlap, or when one is an object type and the
    other can't have a property that the first requires, with a value that the first allows.
    """
    resolved = [scope.resolve(branch) for branch in branches]
    return all(_disjoint(first, second) for first, second in combinations(resolved, 2))


def _disjoint(first: tuple[Any, Scope], second: tuple[Any, Scope]) -> bool:
    schema_a, schema_b = first[0], second[0]
    if not isinstance(schema_a, dict) or not isinstance(schema_b, dict):
        return False
    if not _overlapping_types(schema_a) & _overlapping_types(schema_b):
        return True
    if "object" not in (schema_a.get("type"), schema_b.get("type")):
        return False
    return _excludes(first, second) or _excludes(second, first)


def _overlapping_types(schema: dict[str, Any]) -> set[str]:
    types = _types(schema.get("type"))
    if types & {"number", "integer"}:
        types |= {"number", "integer"}
    return types


def _excludes(first: tuple[Any, Scope], second: tuple[Any, Scope]) -> bool:
    """Whether every object of ``first`` has a property that no object of ``second`` has with that value."""
    (schema_a, scope_a), (schema_b, scope_b) = first, second
    properties_a, properties_b = schema_a.get("properties", {}), schema_b.get("properties", {})
    for name in schema_a.get("required", []):
        if name not in properties_b:
            if schema_b.get("additionalProperties") is False and not schema_b.get("patternProperties"):
                return True
            continue
        values_a = _allowed_values(scope_a.resolve(properties_a.get(name, True))[0])
        values_b = _allowed_values(scope_b.resolve(properties_b[name])[0])
        if values_a is not None and values_b is not None and not values_a & values_b:
            return True
    return False


def _allowed_values(schema: Any) -> set[str] | None:
    """The JSON texts of the values a ``const`` or ``enum`` schema allows, or ``None`` for others."""
    if isinstance(schema, dict) and "const" in schema:
        return {json.dumps(schema["const"], sort_keys=True)}
    if isinstance(schema, dict) and isinstance(schema.get("enum"), list):
        return {json.dumps(value, sort_keys=True) for value in schema["enum"]}
    return None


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


def _semantic(node: Any) -> Any:
    """``node`` without annotations, so that a documentation change compares equal."""
    if isinstance(node, list):
        return [_semantic(item) for item in node]
    if not isinstance(node, dict):
        return node
    result = {}
    for key, value in node.items():
        if key in ANNOTATIONS or key.startswith("x-"):
            continue
        if key in DATA_KEYWORDS:
            result[key] = value
        elif key in SCHEMA_MAPS and isinstance(value, dict):
            result[key] = {name: _semantic(schema) for name, schema in value.items()}
        else:
            result[key] = _semantic(value)
    return result


def _strict_refs(node: Any, scope: Scope, strict: bool = False) -> Iterator[str]:
    """The ``$ref``s at or below a strict keyword in schema ``node``; with ``strict``, every ``$ref``."""
    if isinstance(node, list):
        for item in node:
            yield from _strict_refs(item, scope, strict)
        return
    if not isinstance(node, dict):
        return
    if strict and isinstance(node.get("$ref"), str):
        yield node["$ref"]
    for key, value in node.items():
        if key in DATA_KEYWORDS or key in ANNOTATIONS:
            continue
        if key in SCHEMA_MAPS and isinstance(value, dict):
            for schema in value.values():
                yield from _strict_refs(schema, scope, strict)
        else:
            yield from _strict_refs(value, scope, strict or _is_strict(key, value, scope))


def _is_strict(keyword: str, value: Any, scope: Scope) -> bool:
    if keyword == "oneOf":
        return not (isinstance(value, list) and disjoint_branches(value, scope))
    return keyword in STRICT_KEYWORDS


def same_json(old: Any, new: Any) -> bool:
    """Whether two JSON values are equal as JSON texts: ``true`` is not ``1``, and ``1`` is not ``1.0``,
    where Python's ``==`` says both are. Object key order doesn't count."""
    return _json_text(old) == _json_text(new)


def _json_text(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=repr)


def _ref_target(rel_path: str, ref: str) -> tuple[str, str]:
    """``(contract path, JSON pointer)`` that ``ref`` in contract ``rel_path`` points at; the pointer is
    the whole fragment, percent-decoded, and ``ROOT`` for the contract itself."""
    target, _, fragment = ref.partition("#")
    target_path = rel_path
    if target:
        target_path = posixpath.normpath(posixpath.join(posixpath.dirname(rel_path), target))
    return target_path, unquote(fragment)


def _pointer_tokens(pointer: str) -> list[str] | None:
    """The reference tokens of JSON pointer ``pointer``, with ``~1`` and ``~0`` unescaped (RFC 6901), or
    ``None`` when it isn't a pointer."""
    if not pointer.startswith("/"):
        return None
    return [token.replace("~1", "/").replace("~0", "~") for token in pointer[1:].split("/")]


def _pointer_target(schema: Any, pointer: str) -> Any:
    """The schema at ``pointer`` in contract ``schema`` (the root, without ``$defs``, for ``ROOT``), or
    ``None`` when the pointer names nothing."""
    if pointer == ROOT:
        return _definition(schema, ROOT)
    tokens = _pointer_tokens(pointer)
    if tokens is None:
        return None
    node = schema
    for token in tokens:
        if isinstance(node, dict) and token in node:
            node = node[token]
        elif isinstance(node, list) and _is_array_index(token) and int(token) < len(node):
            node = node[int(token)]
        else:
            return None
    return node


def _is_array_index(token: str) -> bool:
    """Whether ``token`` is an RFC 6901 array index: ``0``, or digits without a leading zero."""
    return token == "0" or (token.isascii() and token.isdigit() and not token.startswith("0"))


def _definition_name(pointer: str) -> str:
    """The ``$defs`` entry that JSON pointer ``pointer`` points into, or ``ROOT`` for any other place."""
    tokens = _pointer_tokens(pointer)
    if tokens is not None and len(tokens) > 1 and tokens[0] == "$defs":
        return tokens[1]
    return ROOT


def _definition(schema: Any, name: str) -> Any:
    """The schema of ``$defs`` entry ``name`` (the root, without ``$defs``, for ``ROOT``)."""
    if not isinstance(schema, dict):
        return None
    if name == ROOT:
        return {key: value for key, value in schema.items() if key != "$defs"}
    return schema.get("$defs", {}).get(name)


def _without_definitions(schema: dict[str, Any], names: list[str]) -> dict[str, Any]:
    if not names:
        return schema
    definitions = {name: value for name, value in schema.get("$defs", {}).items() if name not in names}
    return {**schema, "$defs": definitions}


def _types(value: Any) -> set[str]:
    if value is None:
        return {"null", "boolean", "object", "array", "number", "integer", "string"}
    return set(value) if isinstance(value, list) else {value}


def _announces_break(old: str | None, new: str | None) -> bool:
    """Whether going from ``old`` to ``new`` announces a breaking change: a higher major, or, while both are
    0.x, a higher minor (semver §4; ADR-0026, cut 13). A missing version is below every version."""
    old_major, old_minor = _major_minor(old)
    new_major, new_minor = _major_minor(new)
    if new_major != old_major:
        return new_major > old_major
    return new_major == 0 and new_minor > old_minor


def _major_minor(version: str | None) -> tuple[int, int]:
    if not version:
        return -1, -1
    major, _, rest = version.partition(".")
    return int(major), int(rest.split(".", 1)[0])


def _escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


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


def _nested_refs(schema: Any) -> list[str]:
    """Every ``$ref`` string inside ``schema``, at any depth."""
    found: list[str] = []
    stack = [schema]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if isinstance(node.get("$ref"), str):
                found.append(node["$ref"])
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return found


def _without_version(schema: Any) -> Any:
    if not isinstance(schema, dict):
        return schema
    return {key: value for key, value in schema.items() if key != "x-version"}


def _equivalent_entry(keyword: str, old: Any, new: Any, scope: Scope) -> bool:
    if keyword in EQUIVALENT_SCHEMA_MAPS and isinstance(old, dict) and isinstance(new, dict):
        return old.keys() == new.keys() and all(_equivalent(old[name], new[name], scope) for name in old)
    if keyword == "required" and isinstance(old, list) and isinstance(new, list):
        return same_json(sorted(map(str, old)), sorted(map(str, new)))
    return same_json(old, new) if keyword in DATA_KEYWORDS else _equivalent(old, new, scope)


def contracts_at(repo_root: Path, revision: str) -> dict[str, dict[str, Any]]:
    listing = git_output(repo_root, "ls-tree", "-r", "--name-only", revision, "--", f"{SCHEMAS_OUT}/")
    contracts = {}
    for path in listing.splitlines():
        if path.endswith(SCHEMA_SUFFIX):
            rel_path = path.removeprefix(f"{SCHEMAS_OUT}/")
            contracts[rel_path] = json.loads(git_output(repo_root, "show", f"{revision}:{path}"))
    return contracts


def git_output(repo_root: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(["git", *args], cwd=repo_root, capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout if result.returncode == 0 else ""
