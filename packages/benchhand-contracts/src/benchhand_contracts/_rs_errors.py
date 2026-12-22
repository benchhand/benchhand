# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""jsonschema-rs errors as the ``jsonschema`` ``ValidationError`` trees that ``validation`` builds findings from.

jsonschema-rs (the engine behind ``ContractValidator``) has the verdict right and is fast, but its diagnostics
differ from the ones the findings, their tests and the contracts' consumers know. This module rebuilds each error
as the ``ValidationError`` that ``jsonschema`` 4 gave for the same instance:

* the message, written as ``jsonschema`` writes it (``'x' is a required property``, Python ``repr`` of values);
* the keyword that failed, the schema that holds it, and the schema path (no ``$ref`` and no ``if`` in it);
* the errors of each ``anyOf`` and ``oneOf`` branch as ``context``;
* the order: ``jsonschema`` yields errors depth first in the order of the keys of the schema, and
  ``best_match`` keeps the first of equally relevant errors, so the published keyword order is part of the
  diagnostic (the same instance gives the same first violation). jsonschema-rs yields them in its own order, so
  each error gets a rank from its path through the schemas and the list is sorted by it.

A keyword that no contract uses, such as ``unevaluatedProperties``, keeps jsonschema-rs's message. The verdict is
never changed: an error that can't be placed in the schemas is still yielded, last, with the keyword it names.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import jsonschema_rs
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from referencing._core import Resolver

Path = tuple[str | int, ...]
ValidUnder = Callable[[Any, Any], bool]
"""Whether an instance is valid under a subschema of the schemas being validated: ``(subschema, instance)``."""

_REFERENCES = frozenset({"$ref", "$dynamicRef"})
_MEMBER_MAPS = frozenset({"properties", "patternProperties", "dependentSchemas"})
_MEMBER_LISTS = frozenset({"allOf", "anyOf", "oneOf", "prefixItems"})
_CONTAINS = frozenset({"contains", "minContains", "maxContains"})
_UNPLACED = (10**9,)
"""The rank of an error that can't be placed in the schemas: after every error that can."""


class _Unwalkable(Exception):
    """An error's path doesn't lead through the schemas as the walk reads it."""


@dataclass(frozen=True)
class _Located:
    """Where an error is: the schema that holds its keyword (``False`` for a false schema) and the keyword, the
    schema path ``jsonschema`` would give, and the rank that orders it among the errors of one instance."""

    schema: Any
    keyword: str | None
    schema_path: Path
    rank: tuple[int, ...]


class _Walk:
    """A walk down the evaluation path of one error through the schemas, as ``jsonschema`` would run them.

    It follows ``$ref`` through the resolver, and the instance through the error's instance path, so a keyword
    that runs once per member of the instance (``items``, ``additionalProperties``, ``patternProperties``) ranks
    by that member and the errors of one member stay together, as they do when ``jsonschema`` loops."""

    def __init__(
        self, root: Any, resolver: Resolver, instance: Any, instance_path: Iterable[str | int]
    ) -> None:
        self.node = root
        self.resolver = resolver
        self.instance = instance
        self.holder: Any = None
        self.rank: list[int] = []
        self.path: list[str | int] = []
        self._steps = iter(instance_path)
        self._members: str | None = None
        self._owes_a_step = False

    def advance(self, element: str | int) -> None:
        self.holder = self.node
        if self._owes_a_step:
            self._owes_a_step = False
            self._step(ranked=True)
        if self._members is None:
            self._enter_keyword(str(element))
        else:
            self._enter_member(element)

    def _enter_keyword(self, keyword: str) -> None:
        node = self.node
        if not isinstance(node, dict):
            raise _Unwalkable
        # jsonschema runs then and else where if stands.
        anchor = "if" if keyword in ("then", "else") and "if" in node else keyword
        self.rank.append(tuple(node).index(anchor))
        child = node[keyword]
        if keyword in _REFERENCES:
            resolved = self.resolver.lookup(child)
            self.node, self.resolver = resolved.contents, resolved.resolver
            return
        self.path.append(keyword)
        self.node = child
        self._members = keyword if keyword in _MEMBER_MAPS | _MEMBER_LISTS else None
        self._owes_a_step = keyword in ("items", "additionalProperties")

    def _enter_member(self, member: str | int) -> None:
        keyword, self._members = self._members, None
        container = self.node
        self.rank.append(tuple(container).index(member) if isinstance(container, dict) else int(member))
        self.path.append(member)
        self.node = container[member]
        if keyword in ("properties", "patternProperties", "prefixItems"):
            self._step(ranked=keyword == "patternProperties")

    def _step(self, *, ranked: bool) -> None:
        step = next(self._steps, None)
        if step is None:
            raise _Unwalkable
        if ranked:
            self.rank.append(step if isinstance(step, int) else position(self.instance, step))
        self.instance = self.instance[step]


def position(mapping: Any, key: str) -> int:
    """The place of ``key`` among the keys of ``mapping``, in the order ``jsonschema`` would loop over them."""
    for index, name in enumerate(mapping):
        if name == key:
            return index
    raise _Unwalkable


@dataclass(frozen=True)
class _Scene:
    """What one validation judged: the root schema, the resolver in scope at it, and the instance."""

    root: Any
    resolver: Resolver
    instance: Any


def locate(
    scene: _Scene,
    instance_path: Sequence[str | int],
    evaluation_path: Sequence[str | int],
    *,
    names_a_keyword: bool,
    key: str | None = None,
) -> _Located:
    """The place of the error whose evaluation path is ``evaluation_path``: the path ends in a keyword unless
    the error is that of a false schema. ``key`` is the property name a ``propertyNames`` error judges."""
    walk = _Walk(scene.root, scene.resolver, scene.instance, instance_path)
    try:
        for element in evaluation_path:
            walk.advance(element)
        if key is not None:
            walk.rank.append(position(walk.instance, key))
        if not names_a_keyword:
            return _Located(False, None, tuple(walk.path), tuple(walk.rank))
        if not isinstance(walk.holder, dict):
            raise _Unwalkable
        return _Located(walk.holder, str(evaluation_path[-1]), tuple(walk.path), tuple(walk.rank))
    except (_Unwalkable, LookupError, TypeError, ValueError, AttributeError):
        path = tuple(element for element in evaluation_path if element not in _REFERENCES)
        keyword = evaluation_path[-1] if evaluation_path and names_a_keyword else None
        return _Located({}, None if keyword is None else str(keyword), path, _UNPLACED)


def with_empty_keys(instance: Any, path: Sequence[str | int], target: Any) -> list[str | int]:
    """``path`` with the empty keys that jsonschema-rs leaves out of an instance path (``{"a": {"": 0}}`` has the
    path ``["a"]`` for the ``0``), put back where the walk down ``instance`` ends at ``target``. A path that has
    no such place is returned as it is."""
    found = _restored(instance, list(path), target)
    return list(path) if found is None else found


def _restored(node: Any, rest: list[str | int], target: Any) -> list[str | int] | None:
    if not rest and node == target:
        return []
    steps: list[tuple[str | int, list[str | int]]] = []
    if rest and (isinstance(node, list) or (isinstance(node, dict) and rest[0] in node)):
        steps.append((rest[0], rest[1:]))
    if isinstance(node, dict) and "" in node:
        steps.append(("", rest))
    for step, remaining in steps:
        child: Any = node
        try:
            child = child[step]
        except (LookupError, TypeError):
            continue
        below = _restored(child, remaining, target)
        if below is not None:
            return [step, *below]
    return None


def value_at(instance: Any, path: Iterable[str | int]) -> Any:
    """The value of ``instance`` at ``path``."""
    for step in path:
        instance = instance[step]
    return instance


def _types(types: Any, value: Any) -> str:
    listed = [types] if isinstance(types, str) else types
    return f"{repr(value)} is not of type {', '.join(repr(each) for each in listed)}"


def _too_short(limit: Any, value: Any) -> str:
    return f"{repr(value)} {'should be non-empty' if limit == 1 else 'is too short'}"


def _too_long(limit: Any, value: Any) -> str:
    return f"{repr(value)} {'is expected to be empty' if limit == 0 else 'is too long'}"


def _too_few_properties(limit: Any, value: Any) -> str:
    return f"{repr(value)} {'should be non-empty' if limit == 1 else 'does not have enough properties'}"


def _too_many_properties(limit: Any, value: Any) -> str:
    return f"{repr(value)} {'is expected to be empty' if limit == 0 else 'has too many properties'}"


_MESSAGES: dict[str, Callable[[Any, Any], str]] = {
    "type": _types,
    "enum": lambda options, value: f"{repr(value)} is not one of {repr(options)}",
    "const": lambda expected, _value: f"{repr(expected)} was expected",
    "minimum": lambda limit, value: f"{repr(value)} is less than the minimum of {repr(limit)}",
    "maximum": lambda limit, value: f"{repr(value)} is greater than the maximum of {repr(limit)}",
    "exclusiveMinimum": lambda limit, value: (
        f"{repr(value)} is less than or equal to the minimum of {repr(limit)}"
    ),
    "exclusiveMaximum": lambda limit, value: (
        f"{repr(value)} is greater than or equal to the maximum of {repr(limit)}"
    ),
    "multipleOf": lambda divisor, value: f"{repr(value)} is not a multiple of {divisor}",
    "minLength": _too_short,
    "minItems": _too_short,
    "maxLength": _too_long,
    "maxItems": _too_long,
    "minProperties": _too_few_properties,
    "maxProperties": _too_many_properties,
    "uniqueItems": lambda _unique, value: f"{repr(value)} has non-unique elements",
    "pattern": lambda pattern, value: f"{repr(value)} does not match {repr(pattern)}",
    "not": lambda schema, value: f"{repr(value)} should not be valid under {repr(schema)}",
    "anyOf": lambda _schemas, value: f"{repr(value)} is not valid under any of the given schemas",
    "oneOf": lambda _schemas, value: f"{repr(value)} is not valid under any of the given schemas",
}
"""Each keyword's message from the keyword's value in the schema and the value it judged, as ``jsonschema`` 4.26
writes it."""


def _extras(names: Sequence[Any]) -> tuple[str, str]:
    return ", ".join(repr(name) for name in names), "was" if len(names) == 1 else "were"


def _additional_properties(schema: dict[str, Any], unexpected: Sequence[Any]) -> str:
    names = sorted(unexpected, key=str)
    if "patternProperties" in schema:
        patterns = ", ".join(repr(each) for each in sorted(schema["patternProperties"]))
        listed = ", ".join(repr(each) for each in names)
        return f"{listed} {'does' if len(names) == 1 else 'do'} not match any of the regexes: {patterns}"
    return "Additional properties are not allowed (%s %s unexpected)" % _extras(names)  # noqa: UP031


def _triggers(schema: dict[str, Any], value: Any, missing: Any) -> list[str]:
    """The properties of ``dependentRequired`` that ``value`` has and that ask for ``missing``: ``jsonschema``
    gives one error for each, where jsonschema-rs gives one for ``missing``."""
    return [
        name
        for name, needed in schema["dependentRequired"].items()
        if isinstance(value, dict) and name in value and missing in needed
    ]


def _false_schema_places(
    instance_path: list[str | int], evaluation_path: list[str | int]
) -> tuple[list[str | int], list[str | int]]:
    """The instance path and evaluation path of a false schema as ``jsonschema`` gives them. ``jsonschema`` yields
    the error from ``descend`` before ``descend`` adds the member to either path, so the error stays at the
    schema that holds the false one: the object, not the property that a false ``properties`` entry judged."""
    if len(evaluation_path) < 2:
        return instance_path, evaluation_path
    holder = evaluation_path[-2]
    if holder in ("properties", "patternProperties", "prefixItems"):
        return instance_path[:-1], evaluation_path[:-1]
    if holder in ("allOf", "anyOf", "oneOf"):
        return instance_path, evaluation_path[:-1]
    if evaluation_path[-1] in ("items", "additionalProperties"):
        return instance_path[:-1], evaluation_path
    return instance_path, evaluation_path


def _depends(missing: Any, trigger: str) -> str:
    return f"{repr(missing)} is a dependency of {repr(trigger)}"


def _message(keyword: str, schema: dict[str, Any], value: Any, error: jsonschema_rs.ValidationError) -> str:
    """The message of ``error``, a failure of ``keyword`` in ``schema`` by ``value``."""
    data = error.kind.as_dict()
    if keyword == "required":
        return f"{repr(data['property'])} is a required property"
    if keyword == "additionalProperties" and schema[keyword] is False:
        return _additional_properties(schema, data["unexpected"])
    write = _MESSAGES.get(keyword)
    return error.message if write is None else write(schema.get(keyword), value)


@dataclass(frozen=True)
class _Placed:
    """An error with the places its parent's path and schema path end, so its own are relative to them."""

    error: ValidationError
    located: _Located
    path: tuple[str | int, ...]


class ErrorTree:
    """The errors of one instance under one schema, rebuilt as ``jsonschema`` ``ValidationError`` trees."""

    def __init__(self, root: Any, resolver: Resolver, instance: Any, valid_under: ValidUnder) -> None:
        self._scene = _Scene(root, resolver, instance)
        self._instance = instance
        self._valid_under = valid_under

    def build(self, errors: Iterable[jsonschema_rs.ValidationError]) -> list[ValidationError]:
        """``errors`` as ``ValidationError`` trees, in the order ``jsonschema`` yields them."""
        ranked = [found for error in errors for found in self._convert(error, None)]
        ranked.sort(key=lambda found: found[0])
        return _without_repeats([error for _, error in ranked])

    def _convert(
        self,
        error: jsonschema_rs.ValidationError,
        parent: _Placed | None,
        *,
        instance_path: Sequence[str | int] | None = None,
        key: str | None = None,
    ) -> list[tuple[tuple[int, ...], ValidationError]]:
        kind = type(error.kind).__name__
        if kind == "PropertyNames":
            # One error per rejected key, which jsonschema judges as an instance of its own at the object's path.
            nested = error.kind.as_dict()["error"]
            path = with_empty_keys(self._instance, error.instance_path, error.instance)
            return self._convert(nested, parent, instance_path=path, key=nested.instance)
        path = (
            with_empty_keys(self._instance, error.instance_path, error.instance)
            if instance_path is None
            else list(instance_path)
        )
        value = key if key is not None else value_at(self._instance, path)
        evaluation = list(error.evaluation_path)
        if kind == "FalseSchema":
            path, evaluation = _false_schema_places(path, evaluation)
        located = locate(
            self._scene,
            path,
            evaluation,
            names_a_keyword=kind != "FalseSchema",
            key=key,
        )
        where = (located, value, path)
        if located.keyword == "dependentRequired":
            missing = error.kind.as_dict()["property"]
            return [
                (
                    (*located.rank, index),
                    self._error(error, kind, where, parent, said=_depends(missing, name)),
                )
                for index, name in enumerate(_triggers(located.schema, value, missing))
            ]
        return [(located.rank, self._error(error, kind, where, parent))]

    def _error(
        self,
        error: jsonschema_rs.ValidationError,
        kind: str,
        where: tuple[_Located, Any, list[str | int]],
        parent: _Placed | None,
        said: str | None = None,
    ) -> ValidationError:
        located, value, path = where
        message, keyword, schema_path = self._words(error, kind, located, value)
        message = message if said is None else said
        schema = located.schema
        found = ValidationError(
            message,
            validator_value=None if keyword is None or schema is False else schema.get(keyword),
            instance=value,
            schema=schema,
            type_checker=Draft202012Validator.TYPE_CHECKER,
        )
        # A false schema has no keyword, which jsonschema records as None.
        found.__dict__["validator"] = keyword
        context = self._context(error, kind, _Placed(found, located, tuple(path)))
        self._place(found, path, schema_path, parent)
        found.context = context
        for child in context:
            child.parent = found
        return found

    def _place(
        self, found: ValidationError, path: list[str | int], schema_path: Path, parent: _Placed | None
    ) -> None:
        if parent is None:
            found.path.extend(path)
            found.schema_path.extend(schema_path)
        else:
            found.path.extend(path[len(parent.path) :])
            found.schema_path.extend(schema_path[len(parent.located.schema_path) :])

    def _context(
        self, error: jsonschema_rs.ValidationError, kind: str, parent: _Placed
    ) -> list[ValidationError]:
        if kind not in ("AnyOf", "OneOfNotValid"):
            return []
        branches = error.kind.as_dict()["context"]
        ranked = [found for branch in branches for inner in branch for found in self._convert(inner, parent)]
        ranked.sort(key=lambda found: found[0])
        return [inner for _, inner in ranked]

    def _words(
        self, error: jsonschema_rs.ValidationError, kind: str, located: _Located, value: Any
    ) -> tuple[str, str | None, Path]:
        """The message, keyword and schema path of an error: what ``jsonschema`` gives for its keyword."""
        keyword, schema = located.keyword, located.schema
        if keyword is None or schema is False:
            return error.message, None, located.schema_path
        if keyword in _CONTAINS:
            return self._contains(error, located, value)
        if kind == "OneOfMultipleValid":
            return self._valid_under_each(schema, value), keyword, located.schema_path
        return _message(keyword, schema, value, error), keyword, located.schema_path

    def _valid_under_each(self, schema: dict[str, Any], value: Any) -> str:
        branches = schema["oneOf"]
        valid = [branch for branch in branches if self._valid_under(branch, value)]
        shown = [*valid[1:], *valid[:1]]
        return f"{repr(value)} is valid under each of {', '.join(repr(branch) for branch in shown)}"

    def _contains(
        self, error: jsonschema_rs.ValidationError, located: _Located, value: Any
    ) -> tuple[str, str, Path]:
        """The one error ``jsonschema`` gives for ``contains``, ``minContains`` and ``maxContains``, which it
        words by how many items match."""
        schema = located.schema
        path = (*located.schema_path[:-1], "contains")
        matches = sum(1 for item in value if self._valid_under(schema["contains"], item))
        low, high = schema.get("minContains", 1), schema.get("maxContains", len(value))
        if matches > high:
            return f"Too many items match the given schema (expected at most {high})", "maxContains", path
        if matches < low and not matches:
            return f"{repr(value)} does not contain items matching the given schema", "contains", path
        if matches < low:
            message = (
                f"Too few items match the given schema (expected at least {low} but only {matches} matched)"
            )
            return message, "minContains", path
        return error.message, str(located.keyword), located.schema_path


def _without_repeats(errors: list[ValidationError]) -> list[ValidationError]:
    """``errors`` without a second error of the same message at the same place, which jsonschema-rs gives for a
    ``contains`` with ``minContains`` and ``maxContains`` where ``jsonschema`` gives one."""
    seen: set[tuple[tuple[str | int, ...], tuple[str | int, ...], str]] = set()
    kept = []
    for error in errors:
        identity = (tuple(error.path), tuple(error.schema_path), error.message)
        if error.validator in ("contains", "minContains", "maxContains") and identity in seen:
            continue
        seen.add(identity)
        kept.append(error)
    return kept
