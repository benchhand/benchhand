# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The per-kind field rules of an assembly step, read from a published schema (ADR-0017): record/assembly's
`assembly_operation`, and project/assembly's `ProjectOperation`, which states the same rules (design-v8.7 §2,
Assembly operations; M4.8).

`contracts/record/assembly.tsp` owns them, and its `assembly_operation` states them as `allOf` if/then rules:
the fields each kind requires, the fields a kind may carry only (a bench step's few), the fields a kind must not
carry (a place step's joint facts and `closes`), and the fields only some kinds may carry (`retained_by`, the hold
fields, `fixture` and `orientation`). The sub-build key's pattern is the schema's too. Every field name read here
is checked against the generated model's fields, so a schema this reader can't follow fails at import, never
loosens the normalizer. Pure: the packaged schema only, no file of the record.
"""

from __future__ import annotations

import types
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.record.assembly_schema import AssemblyOperation as OperationModel

from benchhand_core.record import documents
from benchhand_core.record.contracts import schema

FIELDS = frozenset(
    field.alias or name for name, field in OperationModel.model_fields.items()
)  # every field record/assembly's assembly_operation has


class StepSchemaError(RuntimeError):
    """The packaged schema's assembly_operation has a rule this reader doesn't know how to read."""


@dataclass(frozen=True)
class StepRules:
    """The per-kind field rules of record/assembly's assembly_operation, by kind."""

    required: Mapping[str, tuple[str, ...]]  # kind -> the fields it requires, in the schema's order
    only: Mapping[
        str, frozenset[str]
    ]  # kind -> the only fields it may carry, for a kind that has such a list
    forbids: Mapping[str, tuple[str, ...]]  # kind -> the fields it must not carry, in the schema's order
    gated: Mapping[str, frozenset[str]]  # field -> the only kinds that may carry it
    sub_build_pattern: str  # a sub-build key: the id of the record subassembly the unit builds


class _Reader:
    """Reads one operation definition's rules, each field name checked against ``fields``, the generated model's."""

    def __init__(self, fields: frozenset[str]) -> None:
        self.fields = fields

    def field(self, name: Any) -> str:
        if name not in self.fields:
            raise StepSchemaError("the operation definition names a field its generated model lacks")
        return name

    def names(self, names: Iterable[Any]) -> tuple[str, ...]:
        return tuple(self.field(name) for name in names)

    def required_sets(self, node: Mapping[str, Any] | None) -> tuple[str, ...]:
        """The fields of `{required: [...]}` or `{anyOf: [{required: [...]}, ...]}`, each one a field that counts
        alone."""
        if not node:
            return ()
        if "anyOf" in node:
            return tuple(name for part in node["anyOf"] for name in self.names(part.get("required", ())))
        return self.names(node.get("required", ()))

    def kind_rule(
        self, rules: dict[str, dict[str, Any]], kinds: tuple[str, ...], then: Mapping[str, Any]
    ) -> None:
        for kind in kinds:
            mine = rules.setdefault(kind, {"required": [], "forbids": []})
            mine["required"].extend(self.names(then.get("required", ())))
            mine["forbids"].extend(self.required_sets(then.get("not")))
            if "propertyNames" in then:
                mine["only"] = frozenset(self.names(then["propertyNames"]["enum"]))

    def gate(
        self, gated: dict[str, frozenset[str]], condition: Mapping[str, Any], then: Mapping[str, Any]
    ) -> None:
        """A rule `if <fields present> then <kind in ...>`: those fields only on those kinds. A rule whose `then`
        asks more than the kind (the path rule, which also requires direction) is the normalizer's own check."""
        kinds = _kinds(then)
        if not kinds or set(then) != {"properties"} or set(then["properties"]) != {"kind"}:
            return
        for name in self.required_sets(condition):
            gated[name] = frozenset(kinds)


def _kinds(node: Mapping[str, Any]) -> tuple[str, ...]:
    """The kinds a schema node's `properties.kind` const or enum names; () when it names none."""
    kind = node.get("properties", {}).get("kind", {})
    if "const" in kind:
        return (kind["const"],)
    return tuple(kind.get("enum", ()))


def _resolved(
    document: Mapping[str, Any], node: Mapping[str, Any], neighbours: Mapping[str, Mapping[str, Any]]
) -> Mapping[str, Any]:
    """`node`, or the definition its `$ref` names: one of `document`'s, or of a neighbour schema by file name."""
    ref = node.get("$ref")
    if ref is None:
        return node
    name, _, fragment = ref.partition("#/$defs/") if isinstance(ref, str) else ("", "", "")
    holder = document if name == "" else neighbours.get(name)
    if not fragment or holder is None:
        raise StepSchemaError("the operation definition refers outside the schemas it is read with")
    return holder["$defs"][fragment]


def read(
    document: Mapping[str, Any],
    definition: str = "assembly_operation",
    fields: frozenset[str] = FIELDS,
    neighbours: Mapping[str, Mapping[str, Any]] | None = None,
) -> StepRules:
    """The StepRules of a schema document's operation definition: record/assembly's assembly_operation by default,
    or project/assembly's ProjectOperation, whose generated model's fields are ``fields``. ``neighbours`` are the
    schemas, by file name, that its sub_build may refer to."""
    reader = _Reader(fields)
    operation = document["$defs"][definition]
    rules: dict[str, dict[str, Any]] = {}
    gated: dict[str, frozenset[str]] = {}
    for rule in operation.get("allOf", ()):
        condition, then = rule.get("if", {}), rule.get("then", {})
        kinds = _kinds(condition)
        if kinds:
            reader.kind_rule(rules, kinds, then)
        else:
            reader.gate(gated, condition, then)
    sub_build = operation["properties"][reader.field("sub_build")]
    pattern = _resolved(document, sub_build, neighbours or {}).get("pattern")
    if not isinstance(pattern, str):
        raise StepSchemaError("the operation definition's sub_build has no pattern")
    return StepRules(
        required=types.MappingProxyType({kind: tuple(mine["required"]) for kind, mine in rules.items()}),
        only=types.MappingProxyType({kind: mine["only"] for kind, mine in rules.items() if "only" in mine}),
        forbids=types.MappingProxyType({kind: tuple(mine["forbids"]) for kind, mine in rules.items()}),
        gated=types.MappingProxyType(gated),
        sub_build_pattern=pattern,
    )


RULES = read(schema(documents.ASSEMBLY.contract))
