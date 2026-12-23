# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Runtime validation against the packaged contracts (ADR-0017).

Schema ids are the ``$id`` of a contract, optionally with a JSON pointer fragment into it, e.g.
``https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/InitializeParams``.

The Python and the generated TypeScript (Ajv) validators agree: ``format`` is an annotation in both,
``pattern`` is an ECMAScript regular expression in both, NaN and Infinity are never valid numbers, and a string or
object key that holds a lone surrogate is never valid I-JSON. The Python engine is jsonschema-rs, whose regular
expressions are Rust's, so a ``pattern`` stays in the portable dialect on which both engines agree
(tests/test_contracts.py). They disagree on one keyword, on purpose: ``x-dimension`` (spec 005, FR-053) is a rule
here, which gives the unit of a quantity its dimension, and an annotation in the generated validators (FR-086).

A violation's ``pointer`` is the real location of the offending value. Its ``quote`` is the rejected value when
that is a scalar, cut to ``QUOTE_MAX_CHARS``; an object or array is never quoted (spec 005, FR-082).
"""

from __future__ import annotations

import copy
import json
import math
import re
import threading
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from importlib.resources.abc import Traversable
from typing import Any
from urllib.parse import quote, unquote, urldefrag

import jsonschema_rs
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError, best_match
from referencing import Registry, Resource
from referencing._core import Resolver
from referencing.exceptions import NoSuchResource, Unresolvable
from referencing.jsonschema import DRAFT202012

from ._legacy_engine import LegacyValidator
from ._rs_errors import ErrorTree
from .models.config.benchhand_schema import RecordSettings
from .quantity import dimension_mismatch

SCHEMA_SUFFIX = ".schema.json"
I_JSON_RULE = "i-json"
"""The message of a violation for a string or key that holds a lone surrogate, which no schema keyword judges."""
QUOTE_MAX_CHARS: int = RecordSettings.model_fields["quote_max_chars"].default
"""The most characters of a violation's ``quote``: the contract default of ``record.quote_max_chars``, since this
package reads no settings."""
UNEXPECTED_MAX_KEYS = 3
"""The most keys a violation's ``unexpected`` names."""


class ContractViolation(ValueError):
    """An instance doesn't match its contract."""

    def __init__(
        self, schema_id: str, pointer: str, schema_path: str, message: str, missing: str | None = None
    ) -> None:
        super().__init__(f"{schema_id}: {pointer or '/'}: {message}")
        self.schema_id = schema_id
        self.pointer = pointer
        """JSON pointer (RFC 6901) to the offending value in the instance; ``""`` is the whole instance."""
        self.schema_path = schema_path
        """Where the failing keyword is, after following every ``$ref``: the ``$id`` of the schema that
        holds it and a JSON pointer, such as ``…/record/common.schema.json#/$defs/revision/pattern``.
        ``""`` for a NaN or Infinity, or a string or key that isn't I-JSON."""
        self.message = message
        """The validator's message. It can quote a whole object or array, so a refusal that leaves the process
        uses ``pointer``, ``schema_path``, ``missing`` and ``quote`` instead."""
        self.missing = missing
        """For a ``required`` violation, the property the schema asks for and the instance lacks."""
        self.quote: str | None = None
        """The rejected value, by :func:`quoted`: a scalar as JSON text cut to ``QUOTE_MAX_CHARS``; None for an
        object, an array, or a value no schema keyword judged. ``violations`` sets it."""
        self.unexpected: tuple[str, ...] = ()
        """For an ``additionalProperties`` violation, the keys the object holds and the schema doesn't declare, each
        as JSON text cut by :func:`quoted`, at most ``UNEXPECTED_MAX_KEYS`` of them. ``violations`` sets it."""


class UnknownSchemaError(LookupError):
    """No packaged contract has this schema id, or its fragment doesn't resolve."""


def validate(schema_id: str, instance: Any) -> None:
    """Raise :class:`ContractViolation` unless ``instance`` matches the schema at ``schema_id``."""
    found = violations(schema_id, instance)
    if found:
        raise found[0]


def schema_at(schema_id: str) -> Any:
    """A copy of the schema at ``schema_id``, a packaged contract's ``$id`` with an optional JSON pointer
    fragment, such as a violation's ``schema_path`` without its keyword. Raise :class:`UnknownSchemaError` if
    no packaged contract has it, or its fragment points at nothing or isn't a valid pointer."""
    return copy.deepcopy(_resolved(schema_id))


def root_schema_id(schema_id: str) -> str | None:
    """The ``$id`` of the packaged contract that ``schema_id`` names as a whole, or None when it names a part of
    one, such as ``…#/$defs/Name``. It resolves ``schema_id`` as the validator does, so every spelling the
    validator takes for a contract's root gives that contract's ``$id``: the ``$id`` itself, and, once the
    reference holds a ``#``, every form the URL parser folds when it splits the fragment off. Those are an empty
    fragment (a trailing ``#``), the scheme in any case, an empty query or empty parameters, leading spaces and C0
    controls, and a tab, line feed or carriage return anywhere. A caller that keys a table by a contract's ``$id``
    looks up this, never the reference as spelled (PR #213 review r2, P1). Raise :class:`UnknownSchemaError` as
    :func:`schema_at` does."""
    node = _resolved(schema_id)
    found = node.get("$id") if isinstance(node, dict) else None
    if not isinstance(found, str):
        return None
    try:
        root = _registry()[found].contents
    except NoSuchResource:
        return None
    return found if root is node else None


# What ``referencing`` raises for a reference that points at nothing. A non-numeric index into an array, or a
# malformed $id on the way, is a ValueError. A pointer through a scalar is a TypeError below a boolean and an
# AttributeError below other scalars or a schema whose $id is no string.
_LOOKUP_FAILURES = (Unresolvable, ValueError, TypeError, AttributeError)


def _look_up(resolver: Resolver, ref: str) -> Any:
    """``resolver.lookup(ref)``, refusing a pointer that steps through a string. ``referencing`` indexes a
    string as a sequence, so ``…/required/0/0`` would give the first character of a name (PR #315 review r1).
    It walks the pointer as ``referencing`` does (the fragment of a ``#…`` ref taken verbatim, decoded before it
    is split) over the document one lookup gives, then applies the fragment through that lookup's resolver, so
    a retrieving registry fetches the document once and a relative ref keeps its base (reviews r2, r3)."""
    head, sep, raw = ref.partition("#")
    fragment = raw if not head else urldefrag(ref).fragment
    if not sep or not fragment.startswith("/"):
        return resolver.lookup(ref)
    document = resolver.lookup(f"{head}#")
    _refuse_a_step_through_a_string(document.contents, fragment, ref)
    # The document's resolver has its URI as base, so the fragment alone points into the same document.
    return document.resolver.lookup(f"#{fragment}")


def _refuse_a_step_through_a_string(contents: Any, fragment: str, ref: str) -> None:
    for segment in unquote(fragment[1:]).split("/"):
        if isinstance(contents, str):
            raise Unresolvable(ref=ref)
        try:
            if isinstance(contents, Sequence):
                contents = contents[int(segment)]
            else:
                contents = contents[segment.replace("~1", "/").replace("~0", "~")]
        except (LookupError, ValueError, TypeError):
            return  # The lookup itself refuses the ref.


def _resolved(schema_id: str) -> Any:
    """The packaged schema at ``schema_id`` itself, not a copy, by the resolver the validator uses."""
    resolver = _registry().resolver()
    try:
        return _look_up(resolver, schema_id).contents
    except _LOOKUP_FAILURES as error:
        raise UnknownSchemaError(schema_id) from error


def violations(schema_id: str, instance: Any, *, registry: Registry | None = None) -> list[ContractViolation]:
    """Every way ``instance`` breaks the schema at ``schema_id``, the most relevant first; ``[]`` if none.

    A NaN or Infinity is the only violation reported, since the schema can't judge one. So is a string or an
    object key that holds a lone surrogate, whose rule is ``I_JSON_RULE``: I-JSON (RFC 7493) forbids one, RFC 8785
    can't write one, and no portable pattern can refuse one. A list or object that
    holds itself, as a recursive YAML alias builds one, is refused with the same rule at the container that
    repeats its ancestor, since no JSON text can write it. So is an object with a key that isn't a string, at the
    object, and any other container, such as a tuple or a set, at that container.

    ``registry`` replaces the packaged contracts, for a caller that judges schemas it has just written, such as
    the contracts generator. The validators made for it are kept by the registry object, so a caller that judges
    many instances passes the same one each time.

    jsonschema-rs judges an instance only when it reads it as Python does (``_survives_the_bridge``) and a
    registry only when the Rust copy resolves it as the registry does; the engine before it judges the rest."""
    compiled = _compiled_for(_registry() if registry is None else registry)
    catalog = compiled.catalog
    validator = _validator(schema_id) if registry is None else compiled.validator(schema_id)
    survives = _survives_the_bridge(instance)
    boundary = None if survives else _boundary_violation(schema_id, instance)
    if boundary is not None:
        return [boundary]
    errors = list(validator.errors_of(instance, survives_the_bridge=survives))
    if not errors:
        return []
    first = _best_match(errors, catalog)
    rest = [_best_match([error], catalog) for error in errors]
    rest.sort(key=lambda error: json_pointer(error.absolute_path))
    found: dict[tuple[str, str, str], ContractViolation] = {}
    for error in [first, *rest]:  # best_match of a oneOf error and of its own best branch can agree
        violation = _violation(schema_id, error, catalog)
        found.setdefault((violation.pointer, violation.schema_path, violation.message), violation)
    return _without_url_quotes(list(found.values()))


@dataclass(frozen=True)
class _Catalog:
    """The contracts a validation reads: a registry and the ``$id#pointer`` of each of its subschemas."""

    registry: Registry
    locations: Callable[[], dict[int, str]]


def _catalog_of(registry: Registry) -> _Catalog:
    return _Catalog(registry, cache(lambda: _index_registry(registry)))


def _best_match(errors: list[ValidationError], catalog: _Catalog) -> ValidationError:
    """``best_match``, except at a ``oneOf`` that a ``const`` discriminator decides.

    ``best_match`` picks among the branches of a ``oneOf`` by the depth of their errors, so a branch that the
    instance's tags rule out can win, as the ``design`` branch of record/decision does when a gate decision has a
    bad title: its ``kind`` error is as shallow as the title's. It stops at the ``oneOf`` when two branches fail
    equally deep, which happens whenever the branches share a property, such as ``lock`` in each ``environment``
    branch of provider/manifest. When the instance's tags pick exactly one branch (``_discriminated_branch``),
    that branch's errors are all ``best_match`` sees of the ``oneOf``, and a tie among them is broken by the
    best match of the branch's errors alone. Every other ``oneOf`` is left as it is. This edits ``context`` in
    place, which nothing else reads."""
    for error in errors:
        _keep_the_discriminated_branch(error, catalog)
    best = best_match(errors)
    while best.validator == "oneOf" and _discriminated_branch(best, catalog) is not None:
        best = best_match(best.context)
    return best


def _keep_the_discriminated_branch(error: ValidationError, catalog: _Catalog) -> None:
    """Cut the ``context`` of ``error``, and of each error under it, to the errors of the branch that a
    discriminator picks, wherever one does and that branch has errors."""
    index = _discriminated_branch(error, catalog) if error.validator == "oneOf" else None
    branch = [
        found
        for found in error.context or ()
        if found.relative_schema_path and found.relative_schema_path[0] == index
    ]
    if branch:
        error.context[:] = branch
    for found in error.context or ():
        _keep_the_discriminated_branch(found, catalog)


def _discriminated_branch(error: ValidationError, catalog: _Catalog) -> int | None:
    """The index of the one ``oneOf`` branch that the instance's tags pick, or ``None``. A tag is a property
    that every branch pins with a ``const``, in the branch itself or behind its ``$ref``. Each tag the instance
    gives must equal its branch's ``const`` (JSON Schema equality, so ``1`` equals ``1.0``). Unless the tags
    leave exactly one branch, the report stays at the ``oneOf``."""
    branches = error.validator_value
    if not isinstance(branches, list) or not branches or not isinstance(error.instance, dict):
        return None
    resolver = _resolver_at(error.schema, catalog)
    pinned = [_pinned_properties(branch, resolver) for branch in branches]
    supplied = set(pinned[0]).intersection(*pinned[1:]) & error.instance.keys()
    if not supplied:
        return None
    candidates = set(range(len(branches)))
    for name in supplied:
        value = error.instance[name]
        candidates &= {index for index, consts in enumerate(pinned) if _json_equal(consts[name], value)}
    return candidates.pop() if len(candidates) == 1 else None


def _resolver_at(schema: Any, catalog: _Catalog) -> Resolver:
    """The resolver in scope at ``schema``, a subschema of a packaged contract, so a relative ``$ref`` in it
    resolves as the validator resolved it."""
    resolver = catalog.registry.resolver()
    location = catalog.locations().get(id(schema))
    return resolver if location is None else resolver.lookup(location).resolver


def _pinned_properties(branch: Any, resolver: Resolver) -> dict[str, Any]:
    """Each property that ``branch`` pins with a ``const`` -> its value, following ``branch``'s ``$ref``
    chain. A ``$ref`` already followed is not followed again, so a cycle ends."""
    consts: dict[str, Any] = {}
    seen: set[int] = set()
    nodes: list[_Node] = [(branch, resolver)]
    while nodes:
        schema, scope = nodes.pop()
        if not isinstance(schema, dict) or id(schema) in seen:
            continue
        seen.add(id(schema))
        properties = schema.get("properties")
        for name, subschema in properties.items() if isinstance(properties, dict) else ():
            if isinstance(subschema, dict) and "const" in subschema:
                consts.setdefault(name, subschema["const"])
        if isinstance(schema.get("$ref"), str):
            nodes.extend(_lookup(scope, schema["$ref"]))
    return consts


def _json_equal(one: Any, other: Any) -> bool:
    """JSON Schema equality: numbers by value, so ``1`` equals ``1.0``; a boolean is never a number."""
    if isinstance(one, bool) or isinstance(other, bool):
        return type(one) is type(other) and one == other
    if isinstance(one, int | float) and isinstance(other, int | float):
        return one == other
    if isinstance(one, list) and isinstance(other, list):
        return len(one) == len(other) and all(map(_json_equal, one, other))
    if isinstance(one, dict) and isinstance(other, dict):
        return one.keys() == other.keys() and all(
            _json_equal(value, other[key]) for key, value in one.items()
        )
    return type(one) is type(other) and one == other


class ContractValidator:
    """JSON Schema 2020-12 over jsonschema-rs, with the errors of ``jsonschema``.

    ``registry`` holds the schemas that ``$ref`` names. ``format`` is an annotation and a ``pattern`` is an
    ECMAScript regular expression in the portable dialect (no lookaround), which Rust's engine reads as ECMAScript
    does and matches in linear time. Nothing is fetched.

    jsonschema-rs judges an instance only when it reads it as Python does (``_survives_the_bridge``): it reads NaN
    as null, Infinity as null and an object key that isn't a string as a string, and it may read a subclass of a
    list or dict, an integer outside 64 bits, or a negative zero differently. It judges a registry only when its
    copy resolves references as the registry does: not when the registry has a ``retrieve`` function or a resource
    the copy can't import. The engine before it (``LegacyValidator``) judges what jsonschema-rs does not, and gives
    the errors of an instance with an empty object key, whose path jsonschema-rs can't give.
    ``violations`` refuses NaN, Infinity and a lone surrogate first. A caller of the class itself does that too, or
    has no such value."""

    check_schema = Draft202012Validator.check_schema

    def __init__(self, schema: Any, *, registry: Registry | None = None) -> None:
        self.schema = schema
        self._registry = Registry() if registry is None else registry
        compiled = _compiled_for(self._registry)
        self._catalog = compiled.catalog
        self._engine_registry = compiled.engine_registry
        self._engine = (
            None if self._engine_registry is None else _engine(schema, self._engine_registry, base_uri=None)
        )
        self._legacy = LegacyValidator(schema, registry=self._registry)

    def is_valid(self, instance: Any) -> bool:
        if self._engine is None or not _survives_the_bridge(instance):
            return self._legacy.is_valid(instance)
        try:
            return self._engine.is_valid(instance)
        except (
            ValueError
        ):  # jsonschema-rs nests less deep than the engine before it: judged as that engine judged it
            return self._legacy.is_valid(instance)

    def iter_errors(self, instance: Any) -> Iterator[ValidationError]:
        """Every error, in the order ``jsonschema`` yields them."""
        return self.errors_of(instance, survives_the_bridge=_survives_the_bridge(instance))

    def errors_of(self, instance: Any, *, survives_the_bridge: bool) -> Iterator[ValidationError]:
        """``iter_errors`` for a caller that has already asked whether ``instance`` survives the bridge."""
        if self._engine is None or not survives_the_bridge:
            return self._legacy.iter_errors(instance)
        try:
            found = list(self._engine.iter_errors(instance))
        except ValueError:  # "Recursion limit reached": the engine before jsonschema-rs judges it, as it did
            return self._legacy.iter_errors(instance)
        if not found:
            return iter(())  # an empty key only spoils a path, so a valid instance needs no walk for one
        if _has_empty_key(instance):
            return self._legacy.iter_errors(instance)
        resolver = self._registry.resolver_with_root(Resource.from_contents(self.schema, DRAFT202012))
        return iter(ErrorTree(self.schema, resolver, instance, self._valid_under).build(found))

    def validate(self, instance: Any) -> None:
        """Raise the first error, if any."""
        for error in self.iter_errors(instance):
            raise error

    def _valid_under(self, subschema: Any, instance: Any) -> bool:
        if isinstance(subschema, bool):
            return subschema
        assert self._engine_registry is not None  # only the jsonschema-rs errors are worded here
        location = self._catalog.locations().get(id(subschema), "")
        return _engine(
            subschema, self._engine_registry, base_uri=location.partition("#")[0] or None
        ).is_valid(instance)


class _XDimension:
    """The ``x-dimension`` keyword for jsonschema-rs, which builds one for each schema that holds it (spec 005,
    FR-053). The verdict is ``dimension_mismatch``'s, as it is in the engine before it."""

    def __init__(self, parent_schema: dict[str, Any], value: Any, schema_path: list[str | int]) -> None:
        self._expected = value

    def validate(self, instance: Any) -> None:
        message = dimension_mismatch(instance, self._expected)
        if message is not None:
            raise ValueError(message)


_KEYWORDS: dict[str, type[jsonschema_rs.KeywordValidator]] = {"x-dimension": _XDimension}


def _engine(
    schema: Any, engine_registry: jsonschema_rs.Registry, *, base_uri: str | None
) -> jsonschema_rs.Draft202012Validator:
    return jsonschema_rs.Draft202012Validator(
        schema,
        keywords=_KEYWORDS,
        registry=engine_registry,
        base_uri=base_uri,
        validate_formats=False,
        pattern_options=jsonschema_rs.RegexOptions(),
        offline=True,
    )


def _lacking_resource(_uri: str) -> Any:
    """What jsonschema-rs reads for a resource that the registry lacks, which it looks for when it builds the
    copy, whether or not an instance reaches the reference: a schema that refuses everything, so nothing is
    accepted through a reference that points nowhere."""
    return False


_NO_RETRIEVE = Registry()._retrieve  # noqa: SLF001 -- the function a registry made with no ``retrieve`` holds


def _rust_copy(registry: Registry) -> jsonschema_rs.Registry | None:
    """The jsonschema-rs copy of ``registry``, or None where the copy would resolve references differently: a
    registry with a ``retrieve`` function, which the copy never calls, or a resource that the copy can't import.
    Nothing is ever fetched either way."""
    if registry._retrieve is not _NO_RETRIEVE:  # noqa: SLF001
        return None
    try:
        return jsonschema_rs.Registry(
            [(uri, registry.contents(uri)) for uri in registry],
            draft=jsonschema_rs.Draft202012,
            retriever=_lacking_resource,
        )
    except (ValueError, TypeError, jsonschema_rs.ReferencingError):
        return None


@dataclass
class _Compiled:
    """What is made once for a registry: its catalog, its jsonschema-rs copy (None when it can't be judged by
    that engine) and a validator, with its compiled schema, for each schema id that was judged against it."""

    registry: Registry
    catalog: _Catalog
    engine_registry: jsonschema_rs.Registry | None
    validators: dict[str, ContractValidator] = field(default_factory=dict)

    def validator(self, schema_id: str) -> ContractValidator:
        """The validator of ``schema_id``, built with no lock held. Threads that miss together may each build
        one; the first kept is the one every caller gets."""
        with _compiled_lock:
            found = self.validators.get(schema_id)
        if found is not None:
            return found
        made = _validator_in(self.registry, schema_id)
        with _compiled_lock:
            return self.validators.setdefault(schema_id, made)


# A fixed bound, not a setting.
COMPILED_REGISTRIES = 64
"""How many registries keep their compiled validators: the packaged contracts and each tool's output schema, which
core judges every result against. An entry is about 1 MiB and a recompile 1 to 2 ms, so a process that judges
against many registries, such as the fuzz debug worker, which makes a fresh one per tool for each project, stays
within its memory cap and recompiles an evicted one cheaply. An explicit registry that a caller makes anew each time
can't pile up past it."""

_compiled: dict[int, _Compiled] = {}
"""By ``id`` of the registry, which the entry holds, so the id stays the registry's while the entry is kept, and an
entry is returned only for the registry object it holds (``_kept``). The oldest goes first."""

_compiled_lock = threading.Lock()
"""Held for every read and change of ``_compiled`` and of an entry's ``validators``, and never while a registry or
a schema is resolved, retrieved or compiled: a registry's ``retrieve`` may itself validate against that registry."""


def _compiled_for(registry: Registry) -> _Compiled:
    """The entry of ``registry``, compiled with no lock held. Threads that miss together may each compile one; the
    first kept is the one every caller gets, and the others are dropped."""
    with _compiled_lock:
        found = _kept(registry)
    if found is not None:
        return found
    made = _Compiled(registry, _catalog_for(registry), _rust_copy(registry))
    with _compiled_lock:
        found = _kept(registry)
        if found is not None:
            return found
        while len(_compiled) >= COMPILED_REGISTRIES:
            del _compiled[next(iter(_compiled))]
        _compiled[id(registry)] = made
    return made


def _kept(registry: Registry) -> _Compiled | None:
    """The entry of ``registry``; the caller holds ``_compiled_lock``."""
    found = _compiled.get(id(registry))
    return found if found is not None and found.registry is registry else None


def _catalog_for(registry: Registry) -> _Catalog:
    """The catalog of ``registry``, read from ``registry`` alone: the packaged contracts are never loaded for the
    sake of an explicit registry, so one that is missing or malformed can't stop it being judged."""
    packaged = _packaged_catalog
    return packaged if packaged is not None and registry is packaged.registry else _catalog_of(registry)


@cache
def _validator(schema_id: str) -> ContractValidator:
    return _validator_in(_registry(), schema_id)


def _validator_in(registry: Registry, schema_id: str) -> ContractValidator:
    try:
        _look_up(registry.resolver(), schema_id)
    except _LOOKUP_FAILURES as error:
        raise UnknownSchemaError(schema_id) from error
    return ContractValidator({"$ref": _folded(schema_id)}, registry=registry)


URI_FRAGMENT_SAFE = "/%~$:@!&'()*+,;="
"""The characters of a JSON pointer that stay as they are in a URI fragment, and ``%``, so an escape isn't escaped again."""


def _folded(schema_id: str) -> str:
    """``schema_id`` as its URL parser reads it, which is how ``referencing`` reads it and jsonschema-rs does not:
    the spellings of a contract's root that ``root_schema_id`` lists all fold to its ``$id``."""
    uri, fragment = urldefrag(schema_id)
    return f"{uri}#{quote(fragment, safe=URI_FRAGMENT_SAFE)}" if fragment else uri


def _children(visit: _Visit) -> Iterable[tuple[str | int, Any]]:
    """The edges out of ``visit``'s value: an object's keys, a list's indices, none for a scalar. Raise
    :class:`_NotJson` at a mapping with a key that isn't a string, such as YAML's ``null`` or ``1``, and at any
    other container, such as the tuples YAML's ``!!omap`` and ``!!pairs`` build, a set, or the bytes ``!!binary``
    builds, since none is JSON and a container could hide an edge back to an ancestor."""
    value = visit.value
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise _NotJson(visit.path())
        return value.items()
    if isinstance(value, list):
        return enumerate(value)
    if isinstance(value, Collection) and not isinstance(value, str):
        raise _NotJson(visit.path())
    return ()


@dataclass(frozen=True)
class _Visit:
    """A value met on a walk, with the key it is under and the visit of its parent, so a path is built only
    for the value found: a path per value would cost quadratic time in a deep instance."""

    value: Any
    key: str | int = ""
    """The key or index the value is under; the root's, which is under none, is never read."""
    parent: _Visit | None = None

    def path(self) -> tuple[str | int, ...]:
        parts: list[str | int] = []
        visit = self
        while visit.parent is not None:
            parts.append(visit.key)
            visit = visit.parent
        return tuple(reversed(parts))


class _NotJson(Exception):
    """A container no JSON text can write: a list or object inside itself, as a recursive YAML alias builds
    one, an object with a key that isn't a string, or a container that is neither a list nor an object. None of
    them is I-JSON."""

    def __init__(self, parts: tuple[str | int, ...]) -> None:
        super().__init__()
        self.parts = parts
        """The path to the container: the one that repeats one of its ancestors, or the one that isn't JSON.
        It never holds the key that isn't a string."""


def _first(value: Any, found: Callable[[_Visit], bool]) -> tuple[str | int, ...] | None:
    """The path to the first value, in document order, for whose visit ``found`` is true. The walk keeps its
    own stack, so an instance of any depth can't exhaust Python's. It keeps the identity of each container on
    the current path and raises :class:`_NotJson` at one that holds itself, so a cyclic instance ends the walk,
    and at a container that isn't JSON (``_children``). A container met twice on different paths, such as a
    YAML alias used twice, is walked twice."""
    open_containers: set[int] = set()
    stack: list[tuple[_Visit, bool]] = [(_Visit(value), False)]
    while stack:
        visit, leaving = stack.pop()
        if leaving:
            open_containers.remove(id(visit.value))
            continue
        if found(visit):
            return visit.path()
        children = list(_children(visit))
        if not children:
            continue
        if id(visit.value) in open_containers:
            raise _NotJson(visit.path())
        open_containers.add(id(visit.value))
        stack.append((visit, True))
        stack.extend((_Visit(child, key, visit), False) for key, child in reversed(children))
    return None


def _non_finite_number(value: Any) -> tuple[str | int, ...] | None:
    """The path to the first NaN or infinity in ``value``: Python's json accepts them, JSON doesn't."""
    return _first(value, lambda visit: isinstance(visit.value, float) and not math.isfinite(visit.value))


def _is_unicode(text: str) -> bool:
    """``text`` holds no surrogate code point: strict UTF-8 refuses one, as I-JSON does."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _holds_surrogate(visit: _Visit) -> bool:
    if isinstance(visit.key, str) and not _is_unicode(visit.key):
        return True
    return isinstance(visit.value, str) and not _is_unicode(visit.value)


def _lone_surrogate(value: Any) -> tuple[str | int, ...] | None:
    """The path to the first string in ``value`` that holds a surrogate, or to the value under a key that does.
    Python's json reads ``"\\ud800"`` into one, and the engine can't take it."""
    return _first(value, _holds_surrogate)


BRIDGE_INTEGERS = range(-(2**63), 2**64)
"""The integers jsonschema-rs reads exactly: those of a signed or an unsigned 64 bits."""


def _has_empty_key(value: Any) -> bool:
    """Whether an object anywhere in ``value`` has the key ``""``. jsonschema-rs leaves an empty key out of the
    instance path of an error, so a path such as ``/0/x/`` and ``/0//x`` reduce to the same one and can't be told
    apart; the engine before it gives the exact path, so the diagnostics of such an instance come from it."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if "" in item:
                return True
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False


def _survives_the_bridge(value: Any) -> bool:
    """Whether jsonschema-rs reads ``value`` as Python holds it, which also means that the walk for the first value
    no schema judges finds nothing, and in C where it can. ``json`` refuses NaN and infinity, a lone surrogate (when
    the text is encoded), a container that holds itself and anything but a str, number, bool, None, list or dict.
    What it accepts, a walk then holds to exactly those built-in types, since a subclass can say what it likes
    (an ``__eq__`` that is always true, a ``__getitem__`` that differs from its items) and the bridge reads it as
    its base: a dict has only ``str`` keys, an integer is one of ``BRIDGE_INTEGERS``, and a float is finite and not
    -0.0, which JSON writes with its sign and a schema reads as 0. A false answer only sends ``value`` to the
    walk, which also gives the path, and then to the engine before jsonschema-rs (a value nested deeper than
    ``json`` recurses is such a case)."""
    try:
        json.dumps(value, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (ValueError, TypeError, RecursionError, OverflowError, UnicodeEncodeError):
        return False
    pending = [value]
    while pending:
        item = pending.pop()
        kind = type(item)
        if kind is dict:
            if not all(type(key) is str for key in item):
                return False
            pending.extend(item.values())
        elif kind is list:
            pending.extend(item)
        elif not _is_bridge_scalar(item, kind):
            return False
    return True


def _is_bridge_scalar(item: Any, kind: type) -> bool:
    """Whether ``item``, of exactly type ``kind``, is a scalar that the bridge reads unchanged."""
    if kind is int:
        return item in BRIDGE_INTEGERS
    if kind is float:
        return not (item == 0.0 and math.copysign(1.0, item) < 0)
    return kind is str or kind is bool or item is None


def _boundary_violation(schema_id: str, instance: Any) -> ContractViolation | None:
    """The one violation of a value no schema keyword judges, which the schema must never see: a NaN or
    Infinity, a string or key that holds a lone surrogate, or a container that isn't JSON. It quotes nothing."""
    try:
        parts = _non_finite_number(instance)
        if parts is not None:
            message = "NaN and Infinity are not JSON numbers"
            return ContractViolation(schema_id, json_pointer(parts), "", message)
        parts = _lone_surrogate(instance)
    except _NotJson as refused:
        parts = refused.parts
    if parts is None:
        return None
    return ContractViolation(schema_id, json_pointer(parts), "", I_JSON_RULE)


_Node = tuple[Any, Resolver]


def _lookup(resolver: Resolver, ref: str) -> list[_Node]:
    try:
        resolved = _look_up(resolver, ref)
    except _LOOKUP_FAILURES:
        return []
    return [(resolved.contents, resolved.resolver)]


_packaged_catalog: _Catalog | None = None
"""The packaged contracts and the index of their subschemas, made together once by ``_packaged``, so every
validator of a packaged contract reports against the index of the registry it was built on."""

_packaged_lock = threading.Lock()
"""Held while ``_packaged`` reads the packaged contracts, so threads that ask together get the same catalog."""


def _registry() -> Registry:
    return _packaged().registry


def _packaged() -> _Catalog:
    global _packaged_catalog  # noqa: PLW0603 -- set the one time the packaged contracts are read
    found = _packaged_catalog
    if found is not None:
        return found
    with _packaged_lock:
        if _packaged_catalog is None:
            registry = _load_registry()
            locations = _index_registry(registry)
            _packaged_catalog = _Catalog(registry, lambda: locations)
        return _packaged_catalog


def _load_registry() -> Registry:
    """The packaged contracts, read afresh."""
    root = files("benchhand_contracts") / "schemas"
    resources = []
    for path in _schema_files(root):
        contents = json.loads(path.read_text(encoding="utf-8"))
        resources.append((contents["$id"], Resource.from_contents(contents)))
    return Registry().with_resources(resources)


def _schema_files(directory: Traversable) -> Iterable[Traversable]:
    for entry in directory.iterdir():
        if entry.is_dir():
            yield from _schema_files(entry)
        elif entry.name.endswith(SCHEMA_SUFFIX):
            yield entry


def _violation(schema_id: str, error: ValidationError, catalog: _Catalog) -> ContractViolation:
    schema_path = _keyword_location(error, catalog)
    names_a_key = _judges_a_key(error)
    violation = ContractViolation(
        schema_id=schema_id,
        pointer=json_pointer([*error.absolute_path, error.instance] if names_a_key else error.absolute_path),
        schema_path=schema_path,
        message=error.message,
        missing=_missing_property(error),
    )
    violation.unexpected = _unexpected_keys(error)
    # A key is named by the pointer, so it isn't quoted as well.
    if not names_a_key:
        violation.quote = quoted(error.instance)
    return violation


_URL_SCHEMAS = (
    "https://benchhand.dev/contracts/common/url.schema.json#/",
    "https://benchhand.dev/contracts/record/common.schema.json#/$defs/url/",
)
"""The starts of the ``schema_path`` of a violation of a URL type, which refuses userinfo: the shared type
(``contracts/common/url.tsp``), which every URL field of every contract but a record's ``Common.source`` refers
to, and that ``source``'s older ``url``."""


def _without_url_quotes(found: list[ContractViolation]) -> list[ContractViolation]:
    """``found`` with no quote at a place where any violation is of a URL type: a URL's value can hold userinfo,
    and which keyword refuses it, such as its pattern, its format or its length, doesn't change that."""
    url_places = {violation.pointer for violation in found if violation.schema_path.startswith(_URL_SCHEMAS)}
    for violation in found:
        if violation.pointer in url_places:
            violation.quote = None
    return found


_USER_NAMED = frozenset({"properties", "patternProperties", "$defs", "dependentSchemas"})


def _judges_a_key(error: ValidationError) -> bool:
    """Whether ``error`` is of a ``propertyNames`` schema, which jsonschema runs on each key of an object with no
    path to the key, so the instance is the key and the path is the object's. A schema path is keywords, except
    that the element after ``properties`` and the like is a name the user chose, which may be ``propertyNames``."""
    names_next = False
    for element in error.absolute_schema_path:
        if names_next:
            names_next = False
        elif element == "propertyNames":
            return True
        else:
            names_next = element in _USER_NAMED
    return False


def _matches(pattern: str, key: str) -> bool:
    try:
        return re.search(pattern, key) is not None
    except re.error:
        return False


def _is_declared(key: str, declared: object, patterns: object) -> bool:
    """Whether ``key`` is a schema's own ``properties`` name or matches one of its ``patternProperties``."""
    if isinstance(declared, dict) and key in declared:
        return True
    return isinstance(patterns, dict) and any(_matches(pattern, key) for pattern in patterns)


def _unexpected_keys(error: ValidationError) -> tuple[str, ...]:
    """The keys of the object that ``error``'s ``additionalProperties`` refuses, by the schema's own
    ``properties`` and ``patternProperties``, each quoted and the count bounded. A key that isn't I-JSON is left
    out, as the pointer leaves it out."""
    schema, instance = error.schema, error.instance
    if (
        error.validator != "additionalProperties"
        or not isinstance(schema, dict)
        or not isinstance(instance, dict)
    ):
        return ()
    declared = schema.get("properties")
    patterns = schema.get("patternProperties")
    names: list[str] = []
    for key in instance:
        if type(key) is not str or _SURROGATE.search(key) or _is_declared(key, declared, patterns):
            continue
        text = quoted(key)
        if text is not None:
            names.append(text)
        if len(names) == UNEXPECTED_MAX_KEYS:
            break
    return tuple(names)


def _missing_property(error: ValidationError) -> str | None:
    # jsonschema yields one required error per absent property, and names it only in the message.
    required = error.validator_value
    if (
        error.validator != "required"
        or not isinstance(error.instance, dict)
        or not isinstance(required, list)
    ):
        return None
    absent = [name for name in required if name not in error.instance]
    return next((name for name in absent if error.message.startswith(f"{name!r} ")), None)


def _keyword_location(error: ValidationError, catalog: _Catalog) -> str:
    """The ``$id`` and JSON pointer of the failing keyword. jsonschema leaves ``$ref`` out of an error's
    schema path, so the subschema that failed is found by identity among the loaded contracts."""
    location = catalog.locations().get(id(error.schema))
    if location is None or not isinstance(error.validator, str):
        return ""
    return location + json_pointer([error.validator])


def _index_registry(registry: Registry) -> dict[int, str]:
    """``id()`` of every subschema of ``registry`` -> its ``$id#pointer``."""
    locations: dict[int, str] = {}
    for uri in registry:
        _index_schema(registry.contents(uri), f"{uri}#", locations)
    return locations


def _index_schema(node: Any, location: str, locations: dict[int, str]) -> None:
    if isinstance(node, dict):
        locations[id(node)] = location
        children: Iterable[tuple[str | int, Any]] = node.items()
    elif isinstance(node, list):
        children = enumerate(node)
    else:
        return
    for key, child in children:
        _index_schema(child, location + json_pointer([key]), locations)


_SURROGATE = re.compile("[\ud800-\udfff]")


def json_pointer(parts: Iterable[object]) -> str:
    """The JSON pointer (RFC 6901) of ``parts``, the keys and indices from an instance's root; ``""`` for none. A
    part that can't be written as I-JSON text, a key that holds a lone surrogate or isn't exactly a ``str``, ends the
    pointer before it, at the object that holds the key: the pointer never names a member the instance lacks."""
    text = ""
    for part in parts:
        if type(part) is int:
            text += f"/{part}"
        elif type(part) is str and not _SURROGATE.search(part):
            text += "/" + str.replace(str.replace(part, "~", "~0"), "/", "~1")
        else:
            break
    return text


def quoted(value: Any) -> str | None:
    """``value`` as JSON text cut to ``QUOTE_MAX_CHARS``, ending in ``…`` when cut, for a finding to quote; None for
    anything but exactly a ``str``, ``int``, ``float``, ``bool`` or None: an object or an array, which a finding
    never quotes whole (spec 005, FR-082), and any other type, whose methods may be anything. None too for an
    integer that Python won't print. It never raises and does work in proportion to ``QUOTE_MAX_CHARS``, not to
    the size of ``value``."""
    kind = type(value)
    if kind is str:
        text = json.dumps(value[: QUOTE_MAX_CHARS + 1], ensure_ascii=False)  # A character is at least one.
    elif kind is int:
        try:
            text = str(value)
        except ValueError:  # More digits than Python's limit on converting an integer to text.
            return None
    elif kind is float or kind is bool or value is None:
        text = json.dumps(value)
    else:
        return None
    return text if len(text) <= QUOTE_MAX_CHARS else text[: QUOTE_MAX_CHARS - 1] + "…"
