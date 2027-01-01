# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The standalone CEL expressions of a flow file, found from its contract (spec 001, research R4).

Every node that the flow contract types as `Common.Cel.CelExpression` or `CelExpressions` is a standalone
expression, found by following the schema's `$ref`s alongside the document, as docs/contract/versioning.md says
the interpreter finds them. A slot a later contract version adds is found the same way. The walk reads the raw
document, so it finds the expressions of a file that breaks its contract elsewhere too. Under a union whose
discriminator no branch matches, such as a gate with a misspelt `kind`, an expression is found only where every
branch types one, such as a gate's `requires.human`.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urldefrag, urljoin

from benchhand_contracts import schema_at
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.record.finding import pointer as json_pointer

_CEL_SCHEMA = contract_id("common/cel.schema.json")
CEL_EXPRESSION = f"{_CEL_SCHEMA}#/$defs/CelExpression"
CEL_EXPRESSIONS = f"{_CEL_SCHEMA}#/$defs/CelExpressions"

_Branch = tuple[int, int]
"""A branch taken under a union whose discriminator no branch matched: the union's group, and the branch's index
in it."""


class NotAnExpression(ValueError):
    """A node the contract types as a CEL expression holds something other than text (a strict walk only)."""

    def __init__(self, pointer: str, value: object) -> None:
        super().__init__(f"{pointer}: an expression is text, not {type(value).__name__}")
        self.pointer = pointer


@dataclass(frozen=True)
class FoundExpression:
    """A standalone expression: its JSON pointer in the document and its text."""

    pointer: str
    text: str


@dataclass(frozen=True)
class _Visit:
    schema: Any
    base: str
    """The `$id` of the schema document the node is in, which its relative `$ref`s resolve against."""
    instance: Any
    pointer: str
    branches: tuple[_Branch, ...] = ()
    strict: bool = False


@functools.cache
def _schema(uri: str) -> Any:
    # schema_at copies; the walk only reads, so one copy per uri serves every load.
    return schema_at(uri)


def _resolved(visit: _Visit, reference: str) -> _Visit:
    target = urljoin(visit.base, reference)
    return replace(visit, schema=_schema(target), base=urldefrag(target).url)


def _discriminated(branch: _Visit) -> bool:
    # A union branch fits when the instance has every const property the branch names, with that value.
    properties = branch.schema.get("properties", {}) if isinstance(branch.schema, dict) else {}
    constants = {
        name: rule["const"] for name, rule in properties.items() if isinstance(rule, dict) and "const" in rule
    }
    instance = branch.instance
    return not constants or (
        isinstance(instance, dict)
        and all(name in instance and instance[name] == value for name, value in constants.items())
    )


def _cel(visit: _Visit, target: str) -> list[FoundExpression]:
    if target == CEL_EXPRESSION:
        texts = [(visit.pointer, visit.instance)]
    else:
        items = visit.instance if isinstance(visit.instance, list) else []
        texts = [(visit.pointer + json_pointer(index), item) for index, item in enumerate(items)]
    if visit.strict:
        for at, text in texts:
            if not isinstance(text, str):
                raise NotAnExpression(at, text)
    return [FoundExpression(at, text) for at, text in texts if isinstance(text, str)]


def _members(visit: _Visit) -> list[_Visit]:
    schema, instance = visit.schema, visit.instance
    children: list[_Visit] = []
    if isinstance(instance, dict):
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties")
        for key, value in instance.items():
            rule = properties.get(key, extra)
            if isinstance(rule, dict):
                children.append(
                    replace(visit, schema=rule, instance=value, pointer=visit.pointer + json_pointer(key))
                )
    elif isinstance(instance, list) and isinstance(schema.get("items"), dict):
        children.extend(
            replace(visit, schema=schema["items"], instance=item, pointer=visit.pointer + json_pointer(index))
            for index, item in enumerate(instance)
        )
    return children


@dataclass
class _Walk:
    """One walk of a document against its contract: what it found, and under which unmatched branches."""

    groups: list[int] = field(default_factory=list)
    """The number of branches of each union whose discriminator no branch matched."""
    found: dict[str, FoundExpression] = field(default_factory=dict)
    reached: dict[str, set[tuple[_Branch, ...]]] = field(default_factory=dict)

    def union(self, visit: _Visit) -> list[_Visit]:
        schema = visit.schema
        branches = [
            _resolved(visit, branch["$ref"]) if "$ref" in branch else replace(visit, schema=branch)
            for branch in [*schema.get("oneOf", []), *schema.get("anyOf", [])]
        ]
        parts = [replace(visit, schema=part) for part in schema.get("allOf", [])]
        matched = [branch for branch in branches if _discriminated(branch)]
        if branches and not matched:
            group = len(self.groups)
            self.groups.append(len(branches))
            matched = [
                replace(branch, branches=(*branch.branches, (group, index)))
                for index, branch in enumerate(branches)
            ]
        return matched + parts

    def add(self, visit: _Visit, target: str) -> None:
        for expression in _cel(visit, target):
            self.found[expression.pointer] = expression
            self.reached.setdefault(expression.pointer, set()).add(visit.branches)

    def shared(self, pointer: str) -> bool:
        """Whether the expression at `pointer` is reached through every branch of each unmatched union above it."""
        paths = self.reached[pointer]
        if () in paths:
            return True
        taken: dict[int, set[int]] = {}
        for path in paths:
            for group, index in path:
                taken.setdefault(group, set()).add(index)
        return all(len(indices) == self.groups[group] for group, indices in taken.items())


def standalone_expressions(schema_id: str, document: Any, *, strict: bool = False) -> list[FoundExpression]:
    """Every standalone expression in `document`, read against the contract at `schema_id`, in pointer order.
    A node that isn't text is skipped (the contract check reports it), or with `strict` raises `NotAnExpression`."""
    walk = _Walk()
    pending = [_Visit(_schema(schema_id), schema_id, document, "", strict=strict)]
    while pending:
        visit = pending.pop()
        if not isinstance(visit.schema, dict):
            continue
        reference = visit.schema.get("$ref")
        if isinstance(reference, str):
            target = urljoin(visit.base, reference)
            if target in (CEL_EXPRESSION, CEL_EXPRESSIONS):
                walk.add(visit, target)
            else:
                pending.append(_resolved(visit, reference))
            continue
        pending.extend(walk.union(visit))
        pending.extend(_members(visit))
    return [walk.found[at] for at in sorted(walk.found) if walk.shared(at)]
